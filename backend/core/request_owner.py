"""Async ContextVar tracking the verified operator ID across requests and executors."""

from contextvars import ContextVar

request_owner: ContextVar[str] = ContextVar("request_owner", default="default_test_user")
