"""Return-only knowledge-graph extract uses the managed knowledge_graph feature."""

from __future__ import annotations

from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException

from routers import knowledge_graph as kg_router
from utils.llm import knowledge_graph as kg
from utils.llm.knowledge_graph import ExtractedEdge, ExtractedNode, KnowledgeGraphExtraction

UID = 'uid-kg-extract'


async def test_extract_knowledge_graph_returns_client_graph_without_persisting(monkeypatch):
    calls: dict[str, object] = {}

    def fake_extract(uid, text, **kwargs):
        calls['uid'] = uid
        calls['text'] = text
        calls['kwargs'] = kwargs
        return KnowledgeGraphExtraction(
            nodes=[ExtractedNode(label='Neo', node_type='person', aliases=['Thomas'])],
            edges=[ExtractedEdge(source_label='Neo', target_label='Neo', label='is')],
        )

    def fake_to_client(extraction, *, uid):
        calls['client_graph_uid'] = uid
        return {
            'nodes': [{'id': 'n1', 'label': 'Neo', 'node_type': 'person', 'aliases': ['Thomas']}],
            'edges': [],
        }

    monkeypatch.setattr(
        kg_router,
        '_knowledge_graph_llm_module',
        lambda: SimpleNamespace(extract_kg_from_text=fake_extract, extraction_to_client_graph=fake_to_client),
    )
    monkeypatch.setattr(kg_router, 'get_user_name', lambda uid: 'Trinity')

    response = await kg_router.extract_knowledge_graph(
        kg_router.ExtractKnowledgeGraphRequest(text='Neo likes coffee', include_existing=False),
        uid=UID,
    )

    assert response.nodes == [{'id': 'n1', 'label': 'Neo', 'node_type': 'person', 'aliases': ['Thomas']}]
    assert response.edges == []
    assert calls['uid'] == UID
    assert calls['text'] == 'Neo likes coffee'
    assert calls['kwargs']['user_name'] == 'Trinity'
    assert calls['kwargs']['load_existing_from_db'] is False
    # A malformed model response must fail closed rather than look like "no entities".
    assert calls['kwargs']['strict_parse'] is True
    # Client ids are owner-scoped, so the uid must reach the id derivation.
    assert calls['client_graph_uid'] == UID


@pytest.mark.parametrize('include_existing', [True, False])
async def test_extract_uses_only_request_text_for_entities(monkeypatch, include_existing):
    stored = [
        {'id': key, 'label': f'Stored-{key}', 'aliases': [f'Alias-{key}'], 'memory_ids': [key]}
        for key in ('rejected', 'invalidated', 'live')
    ]
    read_nodes = MagicMock(return_value=stored)
    model = MagicMock()
    model.invoke.return_value = SimpleNamespace(
        content='{"nodes":[{"label":"June","aliases":["J"]},{"label":"tea"}],'
        '"edges":[{"source_label":"J","target_label":"tea","label":"likes"}]}'
    )
    monkeypatch.setattr(kg.kg_db, 'get_knowledge_nodes', read_nodes)
    monkeypatch.setattr(kg, 'track_usage', lambda *args: nullcontext())
    monkeypatch.setattr(kg, 'get_llm', lambda feature: model)

    body = kg_router.ExtractKnowledgeGraphRequest(
        text='June (J) likes tea.', user_name='Sample', include_existing=include_existing
    )
    graph = await kg_router.extract_knowledge_graph(body, uid=UID)

    model.invoke.assert_called_once()
    prompt = model.invoke.call_args.args[0]
    assert body.text in prompt
    for node in stored:
        assert node['label'] not in prompt
        assert node['aliases'][0] not in prompt
    read_nodes.assert_not_called()
    assert graph.nodes[0]['aliases'] == ['J']
    assert graph.edges[0]['source_id'] == kg.client_node_id(UID, 'June')
    assert graph.edges[0]['target_id'] == kg.client_node_id(UID, 'tea')


async def test_extract_knowledge_graph_fails_closed_when_extractor_returns_none(monkeypatch):
    monkeypatch.setattr(
        kg_router,
        '_knowledge_graph_llm_module',
        lambda: SimpleNamespace(
            extract_kg_from_text=lambda *args, **kwargs: None,
            extraction_to_client_graph=MagicMock(),
        ),
    )
    monkeypatch.setattr(kg_router, 'get_user_name', lambda uid: 'User')

    with pytest.raises(HTTPException) as exc:
        await kg_router.extract_knowledge_graph(
            kg_router.ExtractKnowledgeGraphRequest(text='something memorable'),
            uid=UID,
        )
    assert exc.value.status_code == 502
