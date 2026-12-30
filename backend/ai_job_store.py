"""Cosmos DB persistence and Azure Queue Storage publisher for AI jobs."""

from __future__ import annotations

import os
from threading import Lock
from typing import Any

from azure.core import MatchConditions
from azure.core.exceptions import AzureError, ResourceExistsError
from azure.cosmos.exceptions import (
    CosmosAccessConditionFailedError,
    CosmosResourceExistsError,
    CosmosResourceNotFoundError,
)
from azure.identity import AzureCliCredential, ManagedIdentityCredential
from azure.storage.queue import QueueClient, TextBase64DecodePolicy, TextBase64EncodePolicy

from ai_jobs import (
    AIJobConflictError,
    AIJobQueueError,
    AIJobQueueMessage,
    AIJobStaleError,
    DEFAULT_AI_QUEUE_NAME,
)
from pattern_store import cosmos_operation, get_chain_repository


def ai_queue_configured() -> bool:
    """Return True when queue storage is configured and not explicitly disabled."""
    flag = os.environ.get("AI_EVALUATION_QUEUE_ENABLED", "").strip().lower()
    if flag in {"0", "false", "no"}:
        return False
    return bool(
        os.environ.get("AzureWebJobsStorage__queueServiceUri", "").strip()
        or os.environ.get("AzureWebJobsStorage", "").strip()
    )


class CosmosAIJobRepository:
    """Stores internal AI job documents in the shared /roomId Cosmos container."""

    def __init__(self, container: Any) -> None:
        self._container = container
        self.last_request_charge: float | None = None

    def _capture_ru(self) -> None:
        try:
            headers = self._container.client_connection.last_response_headers
            raw = headers.get("x-ms-request-charge") if headers else None
            self.last_request_charge = float(raw) if raw is not None else None
        except (AttributeError, TypeError, ValueError):
            self.last_request_charge = None

    def create_job(self, doc: dict[str, Any]) -> dict[str, Any]:
        with cosmos_operation():
            try:
                created = self._container.create_item(body=doc)
                self._capture_ru()
                return created
            except CosmosResourceExistsError:
                raise AIJobConflictError(doc["id"]) from None

    def get_job(self, room_id: str, job_id: str) -> dict[str, Any] | None:
        with cosmos_operation():
            try:
                item = self._container.read_item(item=job_id, partition_key=room_id)
                self._capture_ru()
                return item
            except CosmosResourceNotFoundError:
                return None

    def replace_job(self, doc: dict[str, Any], etag: str) -> dict[str, Any]:
        with cosmos_operation():
            try:
                updated = self._container.replace_item(
                    item=doc["id"],
                    body=doc,
                    etag=etag,
                    match_condition=MatchConditions.IfNotModified,
                    retry_write=0,
                )
                self._capture_ru()
                return updated
            except CosmosAccessConditionFailedError:
                raise AIJobStaleError(doc["id"]) from None

    def list_unqueued_jobs(self, stale_before_iso: str, limit: int = 25) -> list[dict[str, Any]]:
        """Return pending jobs written to Cosmos whose queue push has not been recorded."""
        with cosmos_operation():
            items = list(
                self._container.query_items(
                    query=(
                        "SELECT TOP @limit * FROM c "
                        "WHERE c.type = 'ai_job' AND c.status = 'pending' "
                        "AND (NOT IS_DEFINED(c.queued_at) OR IS_NULL(c.queued_at)) "
                        "AND c.created_at <= @cutoff "
                        "ORDER BY c.created_at ASC"
                    ),
                    parameters=[
                        {"name": "@limit", "value": limit},
                        {"name": "@cutoff", "value": stale_before_iso},
                    ],
                    enable_cross_partition_query=True,
                    max_item_count=limit,
                )
            )
            self._capture_ru()
            return items

    def list_jobs_for_room(self, room_id: str, match_id: str | None = None) -> list[dict[str, Any]]:
        """Single-partition query for all AI jobs belonging to one room (and optional match)."""
        if match_id is None:
            query = "SELECT * FROM c WHERE c.roomId = @roomId AND c.type = 'ai_job'"
            params = [{"name": "@roomId", "value": room_id}]
        else:
            query = (
                "SELECT * FROM c "
                "WHERE c.roomId = @roomId AND c.type = 'ai_job' AND c.match_id = @matchId"
            )
            params = [
                {"name": "@roomId", "value": room_id},
                {"name": "@matchId", "value": match_id},
            ]
        with cosmos_operation():
            items = list(
                self._container.query_items(
                    query=query,
                    parameters=params,
                    partition_key=room_id,
                )
            )
            self._capture_ru()
            return items


class AzureQueueJobPublisher:
    """Publishes base64-encoded JSON job references to Azure Queue Storage."""

    def __init__(self, queue_name: str = DEFAULT_AI_QUEUE_NAME) -> None:
        self.queue_name = queue_name
        self._client: QueueClient | None = None
        self._queue_ensured = False
        self._lock = Lock()

    def _get_client(self) -> QueueClient:
        with self._lock:
            if self._client is not None:
                return self._client

            queue_uri = os.environ.get("AzureWebJobsStorage__queueServiceUri", "").strip()
            if queue_uri:
                client_id = (
                    os.environ.get("AzureWebJobsStorage__clientId")
                    or os.environ.get("AZURE_CLIENT_ID")
                    or None
                )
                cred_mode = os.environ.get("AzureWebJobsStorage__credential", "").strip().lower()
                use_mi = bool(os.environ.get("WEBSITE_SITE_NAME")) or cred_mode == "managedidentity"
                credential = (
                    ManagedIdentityCredential(client_id=client_id) if use_mi else AzureCliCredential()
                )
                self._client = QueueClient(
                    account_url=queue_uri,
                    queue_name=self.queue_name,
                    credential=credential,
                    message_encode_policy=TextBase64EncodePolicy(),
                    message_decode_policy=TextBase64DecodePolicy(),
                )
                return self._client

            conn_str = os.environ.get("AzureWebJobsStorage", "").strip()
            if conn_str:
                self._client = QueueClient.from_connection_string(
                    conn_str=conn_str,
                    queue_name=self.queue_name,
                    message_encode_policy=TextBase64EncodePolicy(),
                    message_decode_policy=TextBase64DecodePolicy(),
                )
                return self._client

            raise AIJobQueueError("Azure Queue Storage is not configured.")

    def send(self, message: AIJobQueueMessage, *, visibility_timeout: int | None = None) -> None:
        try:
            client = self._get_client()
            with self._lock:
                if not self._queue_ensured:
                    try:
                        client.create_queue()
                    except ResourceExistsError:
                        pass
                    self._queue_ensured = True
            kwargs: dict[str, Any] = {}
            if visibility_timeout is not None and visibility_timeout > 0:
                kwargs["visibility_timeout"] = visibility_timeout
            client.send_message(message.model_dump_json(), **kwargs)
        except AzureError as exc:
            raise AIJobQueueError(f"Failed to enqueue AI job: {type(exc).__name__}") from None


_job_publisher: AzureQueueJobPublisher | None = None
_job_publisher_lock = Lock()


def get_ai_job_repository() -> CosmosAIJobRepository:
    return CosmosAIJobRepository(get_chain_repository().container_client)


def get_ai_job_publisher() -> AzureQueueJobPublisher:
    global _job_publisher
    with _job_publisher_lock:
        if _job_publisher is None:
            _job_publisher = AzureQueueJobPublisher(DEFAULT_AI_QUEUE_NAME)
        return _job_publisher