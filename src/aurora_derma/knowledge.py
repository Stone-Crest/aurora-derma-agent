"""Knowledge base: loads the .md and JSON files, builds the search index, and answers searches.
The index is built in a background thread when the server starts, so the port opens immediately
(Render stops a service that does not open its port quickly)."""

import hashlib
import json
import threading
import time
from pathlib import Path

from langchain_chroma import Chroma
from langchain_core.documents import Document
from langchain_openai import OpenAIEmbeddings
from langchain_text_splitters import (
    MarkdownHeaderTextSplitter,
    RecursiveCharacterTextSplitter,
)

from . import config
from .clinic import CLINIC, all_holidays, describe_hours

JSON_SOURCE = config.CLINIC_JSON_FILE


def json_to_documents(data, source_name=JSON_SOURCE):
    docs = []

    def add(doc_type, content, **extra):
        docs.append(
            Document(page_content=content, metadata={"doc_type": doc_type, "source": source_name, **extra})
        )

    clinic = data["clinic"]
    add(
        "contact",
        f"Clinic: {clinic['name']}\nAddress: {clinic['address']}\n"
        f"Phone / WhatsApp: {clinic['phone']}\nEmail: {clinic['email']}",
    )

    for doc in data["doctors"]:
        add(
            "doctor",
            f"Doctor: {doc['name']} ({doc['gender']})\n"
            f"Qualification: {doc['qualification']}\n"
            f"Areas of focus: {', '.join(doc['focus'])}\n"
            f"Consultation hours:\n{describe_hours(doc['working_hours'])}",
            name=doc["name"],
        )

    rules = data["appointment_rules"]
    slots = rules["slot_length_minutes"]
    add(
        "appointment_rules",
        "Appointment rules\n"
        f"Slot length: first visit {slots['first_visit']} min, follow-up {slots['follow_up']} min, "
        f"procedure {slots['procedure']} min, online consultation {slots['online']} min\n"
        f"Bookings can be made up to {rules['max_days_ahead']} days ahead, "
        f"with at least {rules['min_notice_hours']} hours' notice\n"
        f"Free cancellation or rescheduling until {rules['cancel_free_until_hours_before']} hours before the appointment\n"
        f"Late arrival grace period: {rules['late_grace_minutes']} minutes\n"
        f"Details needed to book: {', '.join(d.replace('_', ' ') for d in rules['required_details'])}",
    )

    add(
        "holidays",
        "Clinic holidays (clinic closed): "
        + ", ".join(f"{d:%A %d %B %Y}" for d in sorted(all_holidays(rules))),
    )

    fees = data["consultation_fees_inr"]
    add(
        "fees",
        "Consultation fees\n"
        f"First consultation (in person): Rs. {fees['first_visit']}\n"
        f"Follow-up within 30 days of the previous visit: Rs. {fees['follow_up_within_30_days']}\n"
        f"Follow-up after 30 days: Rs. {fees['follow_up_after_30_days']}\n"
        f"Online video consultation: Rs. {fees['online']}",
    )

    for t in data["treatments"]:
        add(
            "treatment",
            f"Treatment: {t['name']}\nCategory: {t['category']}\n"
            f"Price: Rs. {t['price_inr']} ({t['unit']})\n"
            f"Usual number of sessions: {t['sessions']}\n"
            f"Session duration: {t['duration_min']} minutes\nDowntime: {t['downtime']}",
            name=t["name"],
        )

    policies = data["policies"]
    add("policy", f"Payment methods accepted: {', '.join(policies['payment_methods'])}")
    for key in ("walk_ins", "online_consultation", "refunds", "photos"):
        add("policy", f"{key.replace('_', ' ').capitalize()} policy: {policies[key]}", name=key)

    return docs


def markdown_chunks(directory):
    header_splitter = MarkdownHeaderTextSplitter(
        headers_to_split_on=[("#", "title"), ("##", "section")], strip_headers=False
    )
    size_splitter = RecursiveCharacterTextSplitter(chunk_size=1000, chunk_overlap=150)
    chunks = []
    for md_path in sorted(Path(directory).glob("**/*.md")):
        for section in header_splitter.split_text(md_path.read_text(encoding="utf-8")):
            name = section.metadata.get("section") or section.metadata.get("title") or "About"
            section.metadata = {"doc_type": "overview", "section": name, "source": md_path.name}
            for chunk in size_splitter.split_documents([section]):
                if not chunk.page_content.lstrip().startswith("#"):  # restore a heading lost by splitting
                    chunk.page_content = f"## {name}\n{chunk.page_content}"
                chunks.append(chunk)
    return chunks


def error_chain(e):
    """'APIConnectionError <- LocalProtocolError': the kinds of errors only, never their text (it can contain the key)."""
    names, seen = [], set()
    while e is not None and id(e) not in seen and len(names) < 5:
        seen.add(id(e))
        names.append(type(e).__name__)
        e = e.__cause__ or e.__context__
    return " <- ".join(names)


class KnowledgeIndex:
    MAX_ATTEMPTS = 6

    def __init__(self):
        self._store = None
        self._thread = None
        self._lock = threading.Lock()
        self.ready = threading.Event()
        self.error = None
        self.count = 0
        self.retry_delay = 5  # seconds; doubles each attempt, up to 60

    def build(self):
        embeddings = OpenAIEmbeddings(model=config.EMBED_MODEL, timeout=30, max_retries=1)
        documents = json_to_documents(CLINIC) + markdown_chunks(config.KNOWLEDGE_BASE_DIR)
        manifest = [config.EMBED_MODEL, [(d.page_content, d.metadata) for d in documents]]
        fingerprint = hashlib.sha256(json.dumps(manifest, sort_keys=True).encode()).hexdigest()
        self._store = Chroma(
            collection_name="clinic_" + fingerprint[:36],
            embedding_function=embeddings,
            persist_directory=config.VECTOR_DIR,
            collection_metadata={"hnsw:space": "cosine"},
        )
        if self._store._collection.count() != len(documents):
            self._store.add_documents(documents, ids=[str(i) for i in range(len(documents))])
        self.count = self._store._collection.count()
        self.ready.set()
        print(f"Knowledge index ready: {self.count} documents")

    def _build_with_retries(self):
        delay = self.retry_delay
        for attempt in range(1, self.MAX_ATTEMPTS + 1):
            try:
                self.build()
                self.error = None
                return
            except Exception as e:
                self.error = f"{error_chain(e)} (attempt {attempt} of {self.MAX_ATTEMPTS})"
                print(f"Knowledge index failed to build: {self.error}")
                if attempt == self.MAX_ATTEMPTS:
                    return
                time.sleep(delay)
                delay = min(delay * 2, 60)

    def start_background(self):
        """Builds the index in a thread. Does nothing if it is ready or already being built."""
        with self._lock:
            if self.ready.is_set() or (self._thread is not None and self._thread.is_alive()):
                return
            self._thread = threading.Thread(
                target=self._build_with_retries, daemon=True, name="knowledge-index"
            )
            self._thread.start()

    def ensure_started(self):
        """Called when a visitor writes while the index is not ready: restarts a build that gave up."""
        self.start_background()

    def search(self, query, k=None):
        if not self.ready.is_set():
            raise ValueError(
                "The clinic information is still loading. Ask the patient to try again in a moment."
            )
        k = min(k or config.SEARCH_TOP_K, self.count)
        results = sorted(self._store.similarity_search_with_score(query, k=k), key=lambda x: x[1])
        kept = [(doc, score) for doc, score in results if score <= config.DOC_INCLUSION_MAX_DISTANCE]
        chunks, total = [], 0
        for doc, score in kept:
            total += len(doc.page_content)
            if total > config.MAX_CONTEXT_CHARS and chunks:
                break
            chunks.append(
                {
                    "text": doc.page_content,
                    "source": doc.metadata.get("source"),
                    "topic": doc.metadata.get("section")
                    or doc.metadata.get("name")
                    or doc.metadata.get("doc_type"),
                    "distance": round(float(score), 3),
                }
            )
        return chunks


INDEX = KnowledgeIndex()
