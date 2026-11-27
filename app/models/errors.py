"""Requests the broker refuses. Each carries the matching HTTP status code."""


class BrokerError(Exception):
    status = 400


class InvalidRequest(BrokerError):
    status = 422


class NotFound(BrokerError):
    status = 404


class Conflict(BrokerError):
    status = 409
