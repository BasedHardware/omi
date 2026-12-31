"""Exercise shared entity readers under an HTTP request budget in tests."""

from fastapi import HTTPException, Request, Response

from models.entity_pages import EntityPage, EntitiesResponse
from routers import review
from utils import entity_pages as pages
from utils.other.list_budget import (
    ListReadBudgetExhausted,
    finish_list_budget,
    list_read_budget_for_request,
    resolve_list_read_max_documents,
    OMI_LIST_TRUNCATED_HEADER as HEADER,
)


def mount_entity_readers(app, uid):
    def project(request, response, reader, key, ceiling):
        budget = list_read_budget_for_request(
            request,
            route=reader.__name__,
            owner_uid=uid,
            strict_documents=True,
            max_documents=min(ceiling, resolve_list_read_max_documents(owner_uid=uid)),
        )
        budget.require_bounded_queries = True
        try:
            result = review._call(reader, uid, key, budget=budget)
        except ListReadBudgetExhausted as exc:
            raise HTTPException(503, headers={HEADER: 'true'}) from exc
        finish_list_budget(response, budget)
        return result

    @app.get('/v1/entities/{key}/page', response_model=EntityPage)
    def page(key: str, request: Request, response: Response):
        return project(request, response, pages.get_entity_page, key, 1536)

    @app.get('/v1/conversations/{key}/entities', response_model=EntitiesResponse)
    def chips(key: str, request: Request, response: Response):
        return EntitiesResponse(entities=project(request, response, pages.conversation_entities, key, 768))
