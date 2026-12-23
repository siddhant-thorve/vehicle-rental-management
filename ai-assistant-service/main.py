import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.core.config import (
    CAPGEMINI_API_KEY,
    DEFAULT_CHUNK_OVERLAP,
    DEFAULT_CHUNK_SIZE,
    PROJECT_DOCUMENT_SYNC_INTERVAL_SECONDS,
    SQLITE_DB_PATH,
)
from app.rag.embeddings import EmbeddingIndex
from app.rag.retriever import Retriever
from app.repositories.api_repository import ApiRepository
from app.routers.chat_router import router as chat_router
from app.routers.document_router import router as document_router
from app.routers.retrieval_router import router as retrieval_router
from app.routers.settings_router import router as settings_router
from app.services.ai_service import AIService
from app.services.database_assistant import DatabaseAssistant
from app.services.document_service import DocumentService
from app.vector_store.sqlite_store import SQLiteStore


logger = logging.getLogger(__name__)
store = SQLiteStore(SQLITE_DB_PATH)
index = EmbeddingIndex(store)
retriever = Retriever(store, index)
document_service = DocumentService(store, index)


@asynccontextmanager
async def lifespan(app: FastAPI):
    store.initialize()
    store.set_setting(
        "chunk_size", store.get_setting("chunk_size", DEFAULT_CHUNK_SIZE)
    )
    store.set_setting(
        "chunk_overlap",
        store.get_setting("chunk_overlap", DEFAULT_CHUNK_OVERLAP),
    )
    initial_sync = document_service.sync_project_documents(force_rebuild=True)
    logger.info(
        "Project document sync complete: updated=%s removed=%s skipped=%s",
        initial_sync["updated"],
        initial_sync["removed"],
        initial_sync["skipped"],
    )
    app.state.store = store
    app.state.index = index
    app.state.retriever = retriever
    app.state.document_service = document_service
    app.state.ai_service = AIService()
    app.state.database_assistant = DatabaseAssistant(ApiRepository())

    async def watch_project_documents():
        while True:
            await asyncio.sleep(PROJECT_DOCUMENT_SYNC_INTERVAL_SECONDS)
            try:
                result = await asyncio.to_thread(
                    document_service.sync_project_documents
                )
                if result["updated"] or result["removed"]:
                    logger.info(
                        "Project documents refreshed: updated=%s removed=%s skipped=%s",
                        result["updated"],
                        result["removed"],
                        result["skipped"],
                    )
            except Exception:
                logger.exception("Automatic project document refresh failed")

    watcher = asyncio.create_task(watch_project_documents())
    try:
        yield
    finally:
        watcher.cancel()
        try:
            await watcher
        except asyncio.CancelledError:
            pass


app = FastAPI(
    title="Vehicle Rental AI Assistant",
    version="0.1.0",
    lifespan=lifespan,
)
app.include_router(chat_router)
app.include_router(document_router)
app.include_router(retrieval_router)
app.include_router(settings_router)


@app.get("/health", tags=["Health"])
def health():
    return {
        "status": "ok",
        "sqlite": store.health(),
        "llm_configured": bool(CAPGEMINI_API_KEY),
        "embedding_model": index.vectorizer_type,
        "rag_index": "ready" if index.ready else "empty",
    }

