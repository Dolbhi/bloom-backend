from rest_framework import status
from rest_framework.exceptions import APIException


class Conflict(APIException):
    """409: e.g. already decided by another moderator, email already registered."""

    status_code = status.HTTP_409_CONFLICT
    default_detail = "Conflict with the current state of the resource."
    default_code = "conflict"


class UnprocessableEntity(APIException):
    status_code = status.HTTP_422_UNPROCESSABLE_ENTITY
    default_detail = "The requested state transition is not valid."
    default_code = "unprocessable_entity"
