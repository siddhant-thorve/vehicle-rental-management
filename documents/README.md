# Project RAG Documents

Put project documentation in this folder. The AI Assistant automatically scans
the repository-root `README.md` and this folder when FastAPI starts, then checks
for changes about once a minute while running. Supported formats are PDF, UTF-8
TXT, Markdown, DOCX, CSV, JSON, HTML, and XML. Unsupported formats are skipped
and reported in the backend log.

The root `README.md` and files placed directly in this folder are shared project
knowledge. Use these subfolders for role-specific guides:

- `shared/`: available to all authenticated roles.
- `customer/`: available to customers and admins.
- `branch_staff/`: available to branch staff and admins.
- `admin/`: available to admins only.

The backend enforces these scopes during document retrieval. **Do not place
customer records, credentials, or branch-specific confidential information in
the shared folder.** Files in these explicitly allowed subfolders are versioned;
other local files are ignored by Git by default.

After adding, editing, or removing a supported file, the running AI service
detects the change and updates its RAG index automatically. There is no need to
upload these project documents through Streamlit. Original files stay here;
SQLite stores their extracted text, chunks, and vectors.
