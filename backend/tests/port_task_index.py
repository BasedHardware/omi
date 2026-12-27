"""Loopback provider wiring for port_goldens work-intent recordings."""

from urllib.parse import urlsplit

from pinecone.db_data.index import Index

from database import vector_db
from utils.llm import clients, gateway_client


class ShortInput:
    """One token per byte bounds the short fixtures without downloading a vocabulary."""

    @staticmethod
    def encode_ordinary(text: str) -> bytes:
        encoded = text.encode()
        if len(encoded) >= 8191:
            raise ValueError('work-intent fixture must fit in one embedding batch')
        return encoded


def install_task_index(url: str) -> None:
    target = urlsplit(url)
    if target.scheme != 'http' or target.hostname != '127.0.0.1' or not target.port:
        raise ValueError('expected a loopback provider')
    gateway_client._openai_embedding_encoding = ShortInput
    vector_db.embeddings = clients.embeddings
    vector_db.index = Index(api_key='test-index-key', host=url)
    vector_db._pinecone_index_name = 'demo-index'
