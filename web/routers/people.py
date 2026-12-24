"""Personnes connues. Lecture : tout opérateur connecté ; modification : admin."""

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel

import auth
from deps import get_audit, get_dashboard, get_people
from services.audit import AuditLog
from services.dashboard import DashboardService
from services.people import PeopleService

router = APIRouter(prefix="/api/people", tags=["personnes"])


class RenameBody(BaseModel):
    name: str


@router.get("")
def list_people(people: PeopleService = Depends(get_people), dashboard: DashboardService = Depends(get_dashboard)):
    return people.list(dashboard.last_seen())


@router.get("/{person_id}/photo")
def person_photo(person_id: str, people: PeopleService = Depends(get_people)):
    return Response(people.thumbnail(person_id), media_type="image/jpeg",
                    headers={"Cache-Control": "private, max-age=300"})


@router.post("/{person_id}/rename", dependencies=[Depends(auth.require_admin)])
def rename_person(person_id: str, body: RenameBody, people: PeopleService = Depends(get_people),
                  audit: AuditLog = Depends(get_audit)):
    old_name = people.get(person_id).display_name
    result = people.rename(person_id, body.name)
    audit.log("rename", person_id, f"{old_name} -> {result['name']}")
    return result


@router.delete("/{person_id}", dependencies=[Depends(auth.require_admin)])
def delete_person(person_id: str, people: PeopleService = Depends(get_people), audit: AuditLog = Depends(get_audit)):
    result = people.delete(person_id)
    audit.log("delete", person_id, result["name"])
    return result
