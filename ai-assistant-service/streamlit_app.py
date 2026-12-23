import os

import httpx
import streamlit as st


st.set_page_config(
    page_title="Vehicle Rental AI Assistant",
    page_icon="🚗",
    layout="wide",
)

DEFAULT_SERVICE_URL = os.getenv("AI_SERVICE_URL", "http://127.0.0.1:8006")
st.title("Vehicle Rental AI Assistant")
st.caption(
    "Ask about authorized live rental data or information in your uploaded documents."
)

if "chat_history" not in st.session_state:
    st.session_state.chat_history = []


class ServiceError(Exception):
    pass


def api_request(method: str, path: str, **kwargs):
    base_url = st.session_state.get("service_url", DEFAULT_SERVICE_URL).rstrip("/")
    headers = kwargs.pop("headers", {})
    token = st.session_state.get("access_token", "")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    try:
        response = httpx.request(
            method,
            f"{base_url}{path}",
            headers=headers,
            timeout=60.0,
            **kwargs,
        )
    except httpx.HTTPError as exc:
        raise ServiceError("Could not connect to the AI service.") from exc
    try:
        payload = response.json()
    except ValueError as exc:
        raise ServiceError(f"AI service returned HTTP {response.status_code}.") from exc
    if response.is_error:
        detail = payload.get("detail", "Request failed") if isinstance(payload, dict) else "Request failed"
        raise ServiceError(f"HTTP {response.status_code}: {detail}")
    return payload


def show_error(action):
    try:
        return action()
    except ServiceError as exc:
        st.error(str(exc))
        return None


def load_session():
    if not st.session_state.get("access_token"):
        return None
    try:
        return api_request("GET", "/api/ai/session")
    except ServiceError:
        return None


with st.sidebar:
    st.header("Controls")
    st.text_input("AI service URL", value=DEFAULT_SERVICE_URL, key="service_url")
    st.text_input(
        "Existing system access token",
        type="password",
        key="access_token",
        help="Sign in through the existing system first. The chatbot does not store your password.",
    )
    session = load_session()
    if session:
        st.success(f"Authenticated as {session['role']}")
        if session.get("branch_id") is not None:
            st.caption(f"Authorized branch: {session['branch_id']}")
    else:
        st.info("Enter a valid access token to use chat and document features.")

    st.divider()
    with st.expander("Document Management", expanded=True):
        uploaded_files = st.file_uploader(
            "Upload supported documents",
            type=["pdf", "txt", "md", "docx", "csv", "json", "html", "htm", "xml"],
            accept_multiple_files=True,
        )
        if session and session["role"] == "ADMIN":
            scope_options = ["private", "branch", "shared"]
        elif session and session["role"] == "BRANCH_STAFF":
            scope_options = ["private", "branch"]
        else:
            scope_options = ["private"]
        scope = st.selectbox("Document access scope", scope_options, index=0)
        target_branch_id = None
        if scope == "branch" and session and session["role"] == "ADMIN":
            target_branch_id = st.number_input(
                "Target branch ID", min_value=1, step=1
            )
        if st.button("Process Documents", disabled=not uploaded_files):
            files = [
                ("files", (item.name, item.getvalue(), item.type or "application/octet-stream"))
                for item in uploaded_files
            ]
            upload_params = {"access_scope": scope}
            if target_branch_id is not None:
                upload_params["branch_id"] = int(target_branch_id)
            result = show_error(
                lambda: api_request(
                    "POST",
                    "/api/ai/upload",
                    params=upload_params,
                    files=files,
                )
            )
            if result:
                for item in result["results"]:
                    if item["status"] == "indexed":
                        st.success(
                            f"Indexed {item['filename']} ({item['total_chunks']} chunks)"
                        )
                    elif item["status"] == "duplicate":
                        st.warning(f"Already indexed: {item['filename']}")
                    else:
                        st.error(f"{item.get('filename')}: {item['error']}")

        documents_response = show_error(
            lambda: api_request("GET", "/api/ai/documents")
        )
        documents = documents_response.get("documents", []) if documents_response else []
        documents_by_id = {item["id"]: item for item in documents}
        if documents:
            st.dataframe(
                [
                    {
                        "Filename": item["filename"],
                        "Type": item["file_type"].upper(),
                        "Size (KB)": round(item["file_size"] / 1024, 1),
                        "Chunks": item["total_chunks"],
                        "Scope": item["access_scope"],
                        "Status": item["indexing_status"],
                    }
                    for item in documents
                ],
                use_container_width=True,
                hide_index=True,
            )
            selected_document = st.selectbox(
                "Manage document",
                list(documents_by_id),
                format_func=lambda doc_id: documents_by_id[doc_id]["filename"],
                key="managed_document",
            )
            if st.button("Reprocess selected document"):
                result = show_error(
                    lambda: api_request(
                        "POST",
                        f"/api/ai/documents/{selected_document}/reindex",
                    )
                )
                if result:
                    st.success(
                        f"Reprocessed into {result['total_chunks']} chunks."
                    )
            confirm_delete = st.checkbox("Confirm deleting selected document")
            if st.button("Delete selected document", disabled=not confirm_delete):
                result = show_error(
                    lambda: api_request(
                        "DELETE",
                        f"/api/ai/documents/{selected_document}",
                    )
                )
                if result:
                    st.success("Document deleted.")
                    st.rerun()
            if session and session["role"] == "ADMIN":
                confirm_clear = st.checkbox("Confirm clearing every document")
                if st.button("Clear all documents", disabled=not confirm_clear):
                    result = show_error(
                        lambda: api_request("DELETE", "/api/ai/documents")
                    )
                    if result:
                        st.success("All indexed documents were cleared.")
                        st.rerun()
        else:
            st.caption("No documents are available to this account.")

    with st.expander("Chunking Configuration"):
        current_settings = show_error(
            lambda: api_request("GET", "/api/ai/settings")
        )
        if current_settings:
            chunk_size = st.slider(
                "Chunk Size (characters)",
                min_value=200,
                max_value=3000,
                value=min(max(int(current_settings["chunk_size"]), 200), 3000),
                step=100,
            )
            chunk_overlap = st.slider(
                "Chunk Overlap (characters)",
                min_value=0,
                max_value=1000,
                value=min(max(int(current_settings["chunk_overlap"]), 0), 1000),
                step=50,
            )
            if chunk_overlap >= chunk_size:
                st.warning("Overlap must be smaller than chunk size.")
            can_change_settings = bool(session and session["role"] == "ADMIN")
            if st.button(
                "Apply Chunking Settings",
                disabled=(not can_change_settings or chunk_overlap >= chunk_size),
            ):
                result = show_error(
                    lambda: api_request(
                        "PUT",
                        "/api/ai/settings",
                        json={
                            "chunk_size": chunk_size,
                            "chunk_overlap": chunk_overlap,
                        },
                    )
                )
                if result:
                    st.success("Settings saved. Reprocess documents to apply them.")
            if documents and st.button(
                "Reprocess Documents", disabled=not can_change_settings
            ):
                for item in documents:
                    result = show_error(
                        lambda doc_id=item["id"]: api_request(
                            "POST", f"/api/ai/documents/{doc_id}/reindex"
                        )
                    )
                    if result:
                        st.write(f"Reprocessed {item['filename']}.")

    with st.expander("Chunk Explorer"):
        if documents:
            chosen_doc = st.selectbox(
                "Document",
                list(documents_by_id),
                format_func=lambda doc_id: documents_by_id[doc_id]["filename"],
                key="explorer_document",
            )
            chunk_search = st.text_input("Search chunk text")
            chunk_page = st.number_input("Page", min_value=1, value=1, step=1)
            chunk_params = {
                "limit": 50,
                "offset": (int(chunk_page) - 1) * 50,
            }
            if chunk_search:
                chunk_params["search"] = chunk_search
            chunk_response = show_error(
                lambda: api_request(
                    "GET",
                    f"/api/ai/documents/{chosen_doc}/chunks",
                    params=chunk_params,
                )
            )
            chunks = chunk_response.get("chunks", []) if chunk_response else []
            if chunks:
                chunks_by_id = {item["id"]: item for item in chunks}
                selected_chunk = st.selectbox(
                    "Chunk",
                    list(chunks_by_id),
                    format_func=lambda chunk_id: (
                        f"Chunk {chunks_by_id[chunk_id]['chunk_index'] + 1} — "
                        f"{chunks_by_id[chunk_id]['character_count']} characters"
                    ),
                )
                selected_chunk = chunks_by_id[selected_chunk]
                st.caption(
                    f"ID: {selected_chunk['id']} · "
                    f"Embedding: {selected_chunk['embedding_status']}"
                )
                st.text_area(
                    "Full chunk",
                    value=selected_chunk["chunk_text"],
                    height=220,
                    disabled=True,
                )
            else:
                st.caption("No chunks on this page.")
        else:
            st.caption("Upload a document to explore chunks.")

    with st.expander("Retrieval Settings"):
        top_k = st.slider("Top K", 1, 20, 5)
        threshold = st.slider("Similarity threshold", 0.0, 1.0, 0.2, 0.05)
        retrieval_mode = st.selectbox(
            "Retrieval mode",
            ["automatic", "document", "live", "hybrid"],
            format_func=lambda value: {
                "automatic": "Automatic",
                "document": "Document RAG",
                "live": "Live Database",
                "hybrid": "Hybrid",
            }[value],
        )
        selected_document_ids = st.multiselect(
            "Limit retrieval to documents",
            list(documents_by_id),
            format_func=lambda doc_id: documents_by_id[doc_id]["filename"],
            help="Leave empty to search all documents you are authorized to access.",
        )
        show_scores = st.checkbox("Show similarity scores", value=True)
        show_details = st.checkbox("Show retrieval details", value=True)

    with st.expander("Retrieval Debugger"):
        debug_query = st.text_input("Enter a test query")
        if st.button("Test Retrieval", disabled=not debug_query):
            result = show_error(
                lambda: api_request(
                    "POST",
                    "/api/ai/retrieve",
                    json={
                        "query": debug_query,
                        "top_k": top_k,
                        "similarity_threshold": threshold,
                        "document_ids": selected_document_ids or None,
                    },
                )
            )
            if result:
                st.caption(f"Query: {result['query']}")
                if result["results"]:
                    for item in result["results"]:
                        st.write(
                            f"{item['document_name']} · chunk {item['chunk_index'] + 1} · "
                            f"similarity {item['similarity']:.3f}"
                        )
                        st.code(item["text"])
                else:
                    st.info("No chunks passed the similarity threshold.")

    with st.expander("RAG Statistics"):
        stats = show_error(lambda: api_request("GET", "/api/ai/statistics"))
        if stats:
            st.metric("Documents", stats["total_documents"])
            st.metric("Chunks", stats["total_chunks"])
            st.metric("Indexed vectors", stats["total_vectors"])
            st.metric("Average chunk size", stats["average_chunk_size"])
            st.caption(
                f"Index version {stats['index_version']} · "
                f"Last indexed: {stats['last_indexed_at'] or 'never'}"
            )

    with st.expander("System Status"):
        health = show_error(lambda: api_request("GET", "/health"))
        if health:
            st.write("FastAPI: Connected")
            st.write(f"SQLite: {'Connected' if health['sqlite'] else 'Error'}")
            st.write(
                f"Capgemini: {'Configured' if health['llm_configured'] else 'Not configured'}"
            )
            st.write(f"RAG index: {health['rag_index']}")

    with st.expander("Chat Settings"):
        if st.button("Clear chat history"):
            st.session_state.chat_history = []
            st.rerun()
        show_sources = st.checkbox("Show document sources", value=True)

if st.button("Clear conversation"):
    st.session_state.chat_history = []
    st.rerun()

for message in st.session_state.chat_history:
    with st.chat_message(message["role"]):
        st.markdown(message["content"])
        if message["role"] == "assistant" and show_sources:
            for source in message.get("sources", []):
                with st.expander(f"Source: {source['name']}"):
                    st.caption(source["reference"])
                    if show_scores and source.get("similarity") is not None:
                        st.caption(f"Similarity: {source['similarity']:.3f}")
                    if source.get("preview"):
                        st.write(source["preview"])
            live_source = message.get("live_source")
            if live_source:
                st.caption(f"Live data source: {live_source['name']}")

prompt = st.chat_input("Ask about rentals, vehicles, or your documents")
if prompt:
    if not st.session_state.get("access_token"):
        st.error("Enter your existing system access token in the sidebar first.")
    else:
        st.session_state.chat_history.append({"role": "user", "content": prompt})
        with st.chat_message("user"):
            st.markdown(prompt)
        with st.chat_message("assistant"):
            with st.spinner("Checking authorized sources..."):
                result = show_error(
                    lambda: api_request(
                        "POST",
                        "/api/ai/chat",
                        json={
                            "question": prompt,
                            "mode": retrieval_mode,
                            "top_k": top_k,
                            "similarity_threshold": threshold,
                            "document_ids": selected_document_ids or None,
                            "history": [
                                {
                                    "role": turn["role"],
                                    "content": turn["content"],
                                }
                                for turn in st.session_state.chat_history[:-1][-10:]
                                if turn["role"] in {"user", "assistant"}
                            ],
                        },
                    )
                )
            if result:
                st.markdown(result["answer"])
                st.session_state.chat_history.append(
                    {
                        "role": "assistant",
                        "content": result["answer"],
                        "sources": result["sources"],
                        "live_source": result.get("live_source"),
                    }
                )
                if show_details:
                    st.caption(f"Answer mode: {result['mode']}")
                st.rerun()
