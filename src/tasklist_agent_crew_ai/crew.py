import os

from crewai import Agent, Crew, Process, Task, LLM
from crewai.project import CrewBase, agent, crew, task
from crewai.knowledge.source.text_file_knowledge_source import TextFileKnowledgeSource
from crewai.rag.embeddings.providers.custom.custom_provider import CustomProvider
from .callback_handler.agent_switch_handler import AgentSwitchHandler
from .embeddings.gemini_embedder import GeminiEmbeddingFunction
from .tools.human_interacton_tool import HumanInteractionTool
from .tools.tavity_search_tool import TavilySearchTool


VERBOSE = os.getenv("CREW_VERBOSE", "false").lower() == "true"


@CrewBase
class TasklistAgentCrewAi():
	"""TasklistAgentCrewAi crew"""

	agents_config = 'config/agents.yaml'
	tasks_config = 'config/tasks.yaml'

	def __init__(self, crew_service, google_api_key, tavily_api_key=None):
		self.crew_service = crew_service
		self.google_api_key = google_api_key
		self.tavily_api_key = tavily_api_key

		# Analyst / developer need reasoning; project manager only formats markdown.
		# Gemini 2.5-flash was retired for new accounts in late 2026 — the API
		# now returns 404 with an explicit instruction to switch to 3.5-flash-lite.
		self.llm = LLM(
			model="gemini/gemini-3.5-flash",
			api_key=google_api_key,
		)
		self.llm_lite = LLM(
			model="gemini/gemini-3.5-flash-lite",
			api_key=google_api_key,
		)

		self.text_source = TextFileKnowledgeSource(
			file_paths=["examples.txt"]
		)

	def _build_tools(self, include_search: bool):
		tools = [HumanInteractionTool(crew_service_instance=self.crew_service)]
		if include_search and self.tavily_api_key:
			tools.append(TavilySearchTool(api_key=self.tavily_api_key))
		return tools

	@agent
	def business_analyst(self) -> Agent:
		return Agent(
			config=self.agents_config['business_analyst'],
			llm=self.llm,
			tools=self._build_tools(include_search=True),
			verbose=VERBOSE,
			multimodal=True,
		)

	@agent
	def developer(self) -> Agent:
		return Agent(
			config=self.agents_config['developer'],
			llm=self.llm,
			tools=self._build_tools(include_search=True),
			verbose=VERBOSE,
		)

	@agent
	def project_manager(self) -> Agent:
		return Agent(
			config=self.agents_config['project_manager'],
			llm=self.llm_lite,
			tools=self._build_tools(include_search=False),
			verbose=VERBOSE,
			knowledge_sources=[self.text_source],
			embedder=CustomProvider(
				embedding_callable=GeminiEmbeddingFunction,
				api_key=self.google_api_key,
				model_name="gemini-embedding-001",
			),
		)

	@task
	def requirement_generation_task(self) -> Task:
		return Task(
			config=self.tasks_config['requirement_generation_task'],
		)

	@task
	def execution_plannig_task(self) -> Task:
		return Task(
			config=self.tasks_config['execution_plannig_task'],
		)

	@task
	def task_list_creation_task(self) -> Task:
		return Task(
			config=self.tasks_config['task_list_creation_task'],
		)

	@crew
	def crew(self) -> Crew:
		"""Creates the TasklistAgentCrewAi crew"""

		return Crew(
			agents=self.agents,
			tasks=self.tasks,
			process=Process.sequential,
			verbose=VERBOSE,
			task_callback=AgentSwitchHandler(crew_service_instance=self.crew_service).task_callback,
		)
