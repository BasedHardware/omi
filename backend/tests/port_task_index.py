"""Loopback provider wiring for port_goldens work-intent recordings."""

from urllib.parse import urlsplit

import tiktoken
from pinecone.db_data.index import Index

from database import vector_db
from utils.llm import clients, gateway_client


def install_task_index(url: str) -> None:
    target = urlsplit(url)
    if target.scheme != 'http' or target.hostname != '127.0.0.1' or not target.port:
        raise ValueError('expected a loopback provider')
    encoding = tiktoken.get_encoding('cl100k_base')
    gateway_client._openai_embedding_encoding = lambda: encoding
    clients.embeddings._default = clients.OpenAIEmbeddings(
        model='text-embedding-3-large', api_key='test-only', base_url=url + '/v1'
    )
    vector_db.embeddings = clients.embeddings
    vector_db.index = Index(api_key='test-index-key', host=url)
    vector_db._pinecone_index_name = 'demo-index'
