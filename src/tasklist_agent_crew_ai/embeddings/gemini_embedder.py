from google import genai
from google.genai import types as genai_types

from crewai.rag.embeddings.providers.custom.embedding_callable import (
    CustomEmbeddingFunction,
)


class GeminiEmbeddingFunction(CustomEmbeddingFunction):
    """Chromadb/crewai-compatible embedder using the modern google-genai SDK.

    Avoids chromadb's bundled GoogleGenerativeAiEmbeddingFunction, which still
    goes through the deprecated `google-generativeai` package and crashes on
    current `google-api-core` with "ClientOptions does not accept 'headers'".
    """

    def __init__(
        self,
        api_key: str,
        model_name: str = "gemini-embedding-001",
        task_type: str = "RETRIEVAL_DOCUMENT",
    ):
        self._client = genai.Client(api_key=api_key)
        self._model = model_name
        self._task_type = task_type

    def __call__(self, input):
        docs = list(input)
        config = genai_types.EmbedContentConfig(task_type=self._task_type)
        response = self._client.models.embed_content(
            model=self._model,
            contents=docs,
            config=config,
        )
        return [e.values for e in response.embeddings]
