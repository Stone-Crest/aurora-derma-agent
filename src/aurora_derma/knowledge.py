"""Knowledge base: loads the .md and JSON files, builds the search index, and answers searches.
The index is built in a background thread when the server starts, so the port opens immediately
(Render stops a service that does not open its port quickly)."""
import os
import shutil
import threading
from pathlib import Path

from langchain_chroma import Chroma
from langchain_core.documents import Document
from langchain_openai import OpenAIEmbeddings
from langchain_text_splitters import MarkdownHeaderTextSplitter, RecursiveCharacterTextSplitter

from . import config
from .clinic import CLINIC, all_holidays, describe_hours

JSON_SOURCE = config.CLINIC_JSON_FILE


def json_to_documents(data, source_name=JSON_SOURCE):
    docs = []

    def add(doc_type, content, **extra):
        docs.append(Document(page_content=content, metadata={"doc_type": doc_type, "source": source_name, **extra}))

    clinic = data["clinic"]
    add("contact",
        f"Clinic: {clinic['name']}\nAddress: {clinic['address']}\n"
        f"Phone / WhatsApp: {clinic['phone']}\nEmail: {clinic['email']}")

    for doc in data["doctors"]:
        add("doctor",
            f"Doctor: {doc['name']} ({doc['gender']})\n"
            f"Qualification: {doc['qualification']}\n"
            f"Areas of focus: {', '.join(doc['focus'])}\n"
            f"Consultation hours:\n{describe_hours(doc['working_hours'])}",
            name=doc["name"])

    rules = data["appointment_rules"]
    slots = rules["slot_length_minutes"]
    add("appointment_rules",
        "Appointment rules\n"
        f"Slot length: first visit {slots['first_visit']} min, follow-up {slots['follow_up']} min, "
        f"procedure {slots['procedure']} min, online consultation {slots['online']} min\n"
        f"Bookings can be made up to {rules['max_days_ahead']} days ahead, "
        f"with at least {rules['min_notice_hours']} hours' notice\n"
        f"Free cancellation or rescheduling until {rules['cancel_free_until_hours_before']} hours before the appointment\n"
        f"Late arrival grace period: {rules['late_grace_minutes']} minutes\n"
        f"Details needed to book: {', '.join(d.replace('_', ' ') for d in rules['required_details'])}")

    add("holidays",
        "Clinic holidays (clinic closed): " + ", ".join(f"{d:%A %d %B %Y}" for d in sorted(all_holidays(rules))))

    fees = data["consultation_fees_inr"]
    add("fees",
        "Consultation fees\n"
        f"First consultation (in person): Rs. {fees['first_visit']}\n"
        f"Follow-up within 30 days of the previous visit: Rs. {fees['follow_up_within_30_days']}\n"
        f"Follow-up after 30 days: Rs. {fees['follow_up_after_30_days']}\n"
        f"Online video consultation: Rs. {fees['online']}")

    for t in data["treatments"]:
        add("treatment",
            f"Treatment: {t['name']}\nCategory: {t['category']}\n"
            f"Price: Rs. {t['price_inr']} ({t['unit']})\n"
            f"Usual number of sessions: {t['sessions']}\n"
            f"Session duration: {t['duration_min']} minutes\nDowntime: {t['downtime']}",
            name=t["name"])

    policies = data["policies"]
    add("policy", f"Payment methods accepted: {', '.join(policies['payment_methods'])}")
    for key in ("walk_ins", "online_consultation", "refunds", "photos"):
        add("policy", f"{key.replace('_', ' ').capitalize()} policy: {policies[key]}", name=key)

    return docs


def markdown_chunks(directory):
    header_splitter = MarkdownHeaderTextSplitter(
        headers_to_split_on=[("#", "title"), ("##", "section")], strip_headers=False)
    size_splitter = RecursiveCharacterTextSplitter(chunk_size=1000, chunk_overlap=150)
    chunks = []
    for md_path in sorted(Path(directory).glob("**/*.md")):
        for section in header_splitter.split_text(md_path.read_text(encoding="utf-8")):
            name = section.metadata.get("section") or section.metadata.get("title") or "About"
            section.metadata = {"doc_type": "overview", "section": name, "source": md_path.name}
            for chunk in size_splitter.split_documents([section]):
                if not chunk.page_content.lstrip().startswith("#"):   # restore a heading lost by splitting
                    chunk.page_content = f"## {name}\n{chunk.page_content}"
                chunks.append(chunk)
    return chunks


class KnowledgeIndex:
    def __init__(self):
        self._store = None
        self.ready = threading.Event()
        self.error = None
        self.count = 0

    def build(self):
        embeddings = OpenAIEmbeddings(model=config.EMBED_MODEL, timeout=30, max_retries=1)
        documents = json_to_documents(CLINIC) + markdown_chunks(config.KNOWLEDGE_BASE_DIR)
        if os.path.exists(config.VECTOR_DIR):
            try:
                Chroma(persist_directory=config.VECTOR_DIR, embedding_function=embeddings).delete_collection()
            except Exception:
                shutil.rmtree(config.VECTOR_DIR, ignore_errors=True)
        self._store = Chroma.from_documents(
            documents=documents, embedding=embeddings, persist_directory=config.VECTOR_DIR,
            collection_metadata={"hnsw:space": "cosine"})
        self.count = self._store._collection.count()
        self.ready.set()
        print(f"Knowledge index ready: {self.count} documents")

    def _build_safely(self):
        try:
            self.build()
        except Exception as e:
            self.error = repr(e)
            print(f"Knowledge index failed to build: {e!r}")

    def start_background(self):
        threading.Thread(target=self._build_safely, daemon=True, name="knowledge-index").start()

    def search(self, query, k=None):
        if not self.ready.is_set():
            raise ValueError("The clinic information is still loading. Ask the patient to try again in a moment.")
        k = min(k or config.SEARCH_TOP_K, self.count)
        results = sorted(self._store.similarity_search_with_score(query, k=k), key=lambda x: x[1])
        kept = [(doc, score) for doc, score in results if score <= config.DOC_INCLUSION_MAX_DISTANCE]
        chunks, total = [], 0
        for doc, score in kept:
            total += len(doc.page_content)
            if total > config.MAX_CONTEXT_CHARS and chunks:
                break
            chunks.append({
                "text": doc.page_content,
                "source": doc.metadata.get("source"),
                "topic": doc.metadata.get("section") or doc.metadata.get("name") or doc.metadata.get("doc_type"),
                "distance": round(float(score), 3),
            })
        return chunks


INDEX = KnowledgeIndex()
