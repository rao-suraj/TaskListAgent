import asyncio
import json
import threading
from typing import Dict, Optional
from uuid import uuid4

import httpx
import jwt
from fastapi import APIRouter, HTTPException, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, ConfigDict, Field

from ...tasklist_agent_crew_ai.crew import TasklistAgentCrewAi
from ..auth.jwt_handler import create_jwt, verify_jwt
from ..common.logger import logger
from ..services.crew_service import CrewService


router = APIRouter(tags=["chat"])

session_env_store: Dict[str, Dict] = {}
session_ttl: Dict[str, asyncio.Task] = {}
session_crew_services: Dict[str, CrewService] = {}


class EnvPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    google_api_key: str = Field(
        ...,
        min_length=1,
        description="Your Google API key",
    )
    tavily_api_key: Optional[str] = Field(
        None,
        min_length=1,
        description="Your Tavily API key (optional)",
    )


@router.post("/create-session")
async def create_session(payload: EnvPayload):
    session_id = str(uuid4())
    clean_envs: dict[str, str] = {}

    if not await validate_google_api_key(payload.google_api_key):
        raise HTTPException(status_code=400, detail="Invalid Google API Key")
    clean_envs["GOOGLE_API_KEY"] = payload.google_api_key

    if payload.tavily_api_key:
        if not await validate_tavily_api_key(payload.tavily_api_key):
            raise HTTPException(status_code=400, detail="Invalid Tavily API Key")
        clean_envs["TAVILY_API_KEY"] = payload.tavily_api_key

    session_env_store[session_id] = clean_envs
    token = create_jwt(session_id)
    session_ttl[session_id] = asyncio.create_task(
        expire_session(session_id, delay=900)
    )
    return {"token": token}


async def expire_session(session_id: str, delay: int):
    await asyncio.sleep(delay)
    session_env_store.pop(session_id, None)
    session_ttl.pop(session_id, None)
    session_crew_services.pop(session_id, None)


@router.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    await websocket.accept()

    session_id: Optional[str] = None
    envs: Optional[Dict] = None

    # --- Authenticate with the first inbound frame ---
    try:
        auth_data = await asyncio.wait_for(websocket.receive_text(), timeout=30.0)
        auth_message = json.loads(auth_data)

        if auth_message.get("event") != "auth":
            await websocket.send_json({"type": "error", "message": "First message must be authentication"})
            await websocket.close(code=1008)
            return

        token = auth_message.get("token")
        if not token:
            await websocket.send_json({"type": "error", "message": "Token is required"})
            await websocket.close(code=1008)
            return

        try:
            session_id = verify_jwt(token)
        except jwt.PyJWTError as e:
            logger.error(f"JWT verification failed: {e}")
            await websocket.send_json({"type": "error", "message": "Invalid token"})
            await websocket.close(code=1008)
            return

        if not session_id or session_id not in session_env_store:
            await websocket.send_json({"type": "error", "message": "Invalid or expired session"})
            await websocket.close(code=1008)
            return

        envs = session_env_store[session_id]
        await websocket.send_json({"type": "auth_success", "message": "Authentication successful"})

    except asyncio.TimeoutError:
        await websocket.send_json({"type": "error", "message": "Authentication timeout"})
        await websocket.close(code=1008)
        return
    except json.JSONDecodeError:
        await websocket.send_json({"type": "error", "message": "Invalid JSON format"})
        await websocket.close(code=1008)
        return
    except Exception as e:
        logger.error(f"Authentication error: {e}")
        await websocket.send_json({"type": "error", "message": "Authentication failed"})
        await websocket.close(code=1008)
        return

    # --- Get or create per-session CrewService bound to this event loop ---
    loop = asyncio.get_running_loop()
    if session_id not in session_crew_services:
        session_crew_service = CrewService(loop=loop)
        task_list_crew = TasklistAgentCrewAi(
            google_api_key=envs.get("GOOGLE_API_KEY"),
            tavily_api_key=envs.get("TAVILY_API_KEY"),
            crew_service=session_crew_service,
        ).crew()
        session_crew_service.set_crew(task_list_crew)
        session_crew_services[session_id] = session_crew_service
    else:
        session_crew_service = session_crew_services[session_id]
        session_crew_service.rebind_loop(loop)

    # --- Background tasks: outbound forwarder + heartbeat ---
    async def forward_outbound():
        while True:
            msg = await session_crew_service.outbound.get()
            await websocket.send_json(msg)

    async def heartbeat():
        try:
            while True:
                await asyncio.sleep(30)
                await websocket.send_json({"type": "ping"})
        except Exception:
            pass

    sender_task = asyncio.create_task(forward_outbound())
    heartbeat_task = asyncio.create_task(heartbeat())

    # --- Main receive loop: fully event-driven, no polling ---
    try:
        while True:
            data = await websocket.receive_text()
            user_message = json.loads(data)

            if user_message.get("event") == "auth":
                await websocket.send_json({"type": "info", "message": "Already authenticated"})
                continue

            if user_message.get("event") == "start":
                message = user_message.get("message", "")
                thread = threading.Thread(
                    target=session_crew_service.run_crew_process,
                    args=(message,),
                    daemon=True,
                )
                thread.start()
                await websocket.send_json({"type": "status", "message": "CrewAI process started"})

            elif "answer" in user_message:
                session_crew_service.answer_queue.put(user_message["answer"])
                await websocket.send_json({"type": "confirmation", "message": "Answer received"})

    except WebSocketDisconnect:
        logger.info(f"Client disconnected for session: {session_id}")
        session_crew_services.pop(session_id, None)
    except Exception as e:
        logger.error(f"WebSocket error: {e}")
        try:
            await websocket.close(code=1011)
        except Exception:
            pass
    finally:
        sender_task.cancel()
        heartbeat_task.cancel()


# --- API key validators (async, non-blocking) ---
async def validate_google_api_key(api_key: str) -> bool:
    url = "https://generativelanguage.googleapis.com/v1/models"
    try:
        async with httpx.AsyncClient(timeout=5) as client:
            resp = await client.get(url, params={"key": api_key})
        return resp.status_code == 200
    except Exception:
        return False


async def validate_tavily_api_key(api_key: str) -> bool:
    url = "https://api.tavily.com/search"
    headers = {"Authorization": f"Bearer {api_key}"}
    payload = {"query": "test"}
    try:
        async with httpx.AsyncClient(timeout=5) as client:
            resp = await client.post(url, json=payload, headers=headers)
        return resp.status_code == 200
    except Exception:
        return False
