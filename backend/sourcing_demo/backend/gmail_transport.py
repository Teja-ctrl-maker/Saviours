"""Read Gmail reply metadata and deliver an approved MIME reply in its thread."""

from base64 import urlsafe_b64encode
from email.message import EmailMessage
from email.utils import getaddresses
import json
from pathlib import Path
import re
from typing import Annotated

from google.auth.exceptions import GoogleAuthError
from google.auth.transport.requests import AuthorizedSession
from google.oauth2.credentials import Credentials
from pydantic import Field, StringConstraints, field_validator
from requests import RequestException

from backend import PROJECT_ROOT

from .intake_models import IntakeModel

GMAIL_ROOT = "https://gmail.googleapis.com/gmail/v1/users/me"
GMAIL_DELIVERY_SCOPES = ("https://www.googleapis.com/auth/gmail.readonly", "https://www.googleapis.com/auth/gmail.send")
GMAIL_DELIVERY_TOKEN = PROJECT_ROOT / "sourcing_demo/outputs/supplyguard_workflow_database/.gmail_delivery_token.json"
GmailId = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{1,128}$")]
Address = Annotated[str, StringConstraints(pattern=r"^[^\s<>,;@]+@[^\s<>,;@]+\.[^\s<>,;@]+$", max_length=254)]
MessageId = Annotated[str, StringConstraints(pattern=r"^<[^<>\s@]+@[^<>\s@]+>$", max_length=512)]
_MESSAGE_ID = re.compile(r"<[^<>\s@]+@[^<>\s@]+>")
_REPLY_HEADERS = ("From", "To", "Subject", "Reply-To", "Message-ID", "References", "In-Reply-To")


class GmailUnavailable(RuntimeError):
    """No reliable result was received from the configured Gmail transport."""


class GmailParent(IntakeModel):
    message_id: GmailId
    thread_id: GmailId
    mailbox: Address
    sender: Address
    subject: Annotated[str, Field(min_length=1, max_length=512)]
    rfc_message_id: MessageId
    references: Annotated[list[MessageId], Field(max_length=40)] = Field(default_factory=list)

    @field_validator("subject")
    @classmethod
    def single_line_subject(cls, value: str) -> str:
        if any(char in value for char in "\r\n\0"):
            raise ValueError("The original subject must fit on one header line.")
        return value


class GmailReceipt(IntakeModel):
    message_id: GmailId
    thread_id: GmailId


def _addresses(value: str) -> list[str]:
    return [address.lower() for _, address in getaddresses([value]) if address]


def _headers(message: dict) -> dict[str, str]:
    return {item["name"].lower(): item["value"] for item in message.get("payload", {}).get("headers", [])}


def build_gmail_reply(plan: dict) -> dict:
    parent = GmailParent.model_validate(plan["parent"])
    message = EmailMessage()
    message["From"] = parent.mailbox
    message["To"] = parent.sender
    message["Subject"] = plan["subject"]
    message["Message-ID"] = plan["outbound_message_id"]
    message["In-Reply-To"] = parent.rfc_message_id
    ordered = dict.fromkeys([*parent.references, parent.rfc_message_id])
    message["References"] = " ".join(ordered)
    message.set_content(plan["body"])
    return {"threadId": parent.thread_id, "raw": urlsafe_b64encode(message.as_bytes()).decode("ascii")}


class GmailTransport:
    def __init__(self, token_path: Path, mailbox: str, *, token_json: str | None = None):
        self.token_path = token_path
        self.mailbox = mailbox.lower().strip()
        self._token_json = token_json

    @property
    def ready(self) -> bool:
        return bool(self.mailbox and (self._token_json or self.token_path.is_file()))

    def _session(self) -> AuthorizedSession:
        if not self.ready:
            raise GmailUnavailable("Direct Gmail delivery needs its own read and send authorization.")
        try:
            token = json.loads(self._token_json or self.token_path.read_text(encoding="utf-8"))
            if not isinstance(token, dict) or set(token.get("scopes", [])) != set(GMAIL_DELIVERY_SCOPES):
                raise ValueError("Unexpected Gmail delivery grant.")
            credentials = Credentials.from_authorized_user_info(token, scopes=GMAIL_DELIVERY_SCOPES)
            return AuthorizedSession(credentials)
        except (OSError, ValueError, TypeError, GoogleAuthError) as error:
            raise GmailUnavailable("The Gmail delivery grant is unavailable or invalid.") from error

    @staticmethod
    def _request(session, method: str, path: str, **kwargs) -> dict:
        try:
            with session.request(method, f"{GMAIL_ROOT}{path}", timeout=(5, 15), **kwargs) as response:
                response.raise_for_status()
                return response.json()
        except (GoogleAuthError, TimeoutError, RequestException, ValueError) as error:
            raise GmailUnavailable("Gmail did not confirm the requested operation.") from error

    def _verify_mailbox(self, session) -> None:
        profile = self._request(session, "GET", "/profile")
        if profile.get("emailAddress", "").lower() != self.mailbox:
            raise GmailUnavailable("The authorized Gmail account differs from the configured company mailbox.")

    def _metadata(self, session, message_id: str) -> dict:
        return self._request(session, "GET", f"/messages/{message_id}", params={
            "format": "metadata", "metadataHeaders": list(_REPLY_HEADERS),
        })

    def parent(self, message_id: str) -> GmailParent:
        with self._session() as session:
            self._verify_mailbox(session)
            message = self._metadata(session, message_id)
        headers = _headers(message)
        senders = _addresses(headers.get("from", ""))
        reply_to = _addresses(headers.get("reply-to", ""))
        labels = set(message.get("labelIds", []))
        if (message.get("id") != message_id or labels.intersection({"SENT", "DRAFT", "TRASH", "SPAM"})
                or len(senders) != 1 or senders[0] == self.mailbox or (reply_to and reply_to != senders)):
            raise GmailUnavailable("Gmail could not verify a single supplier reply address on the inbound message.")
        try:
            return GmailParent(message_id=message_id, thread_id=message["threadId"], mailbox=self.mailbox,
                              sender=senders[0], subject=headers["subject"], rfc_message_id=headers["message-id"],
                              references=_MESSAGE_ID.findall(headers.get("references", ""))[-40:])
        except (KeyError, ValueError) as error:
            raise GmailUnavailable("The original Gmail message lacks valid reply headers.") from error

    def _receipt(self, session, plan: dict, message_id: str) -> GmailReceipt:
        message = self._metadata(session, message_id)
        headers = _headers(message)
        parent = plan["parent"]
        if (message.get("id") != message_id or message.get("threadId") != parent["thread_id"]
                or "SENT" not in message.get("labelIds", [])
                or _addresses(headers.get("to", "")) != [parent["sender"]]
                or _addresses(headers.get("from", "")) != [parent["mailbox"]]
                or headers.get("in-reply-to") != parent["rfc_message_id"]):
            raise GmailUnavailable("Gmail did not verify the expected sender, recipient, and reply thread.")
        return GmailReceipt(message_id=message_id, thread_id=message["threadId"])

    def send(self, plan: dict) -> GmailReceipt:
        with self._session() as session:
            self._verify_mailbox(session)
            parent = plan["parent"]
            original = self._metadata(session, parent["message_id"])
            headers = _headers(original)
            reply_to = _addresses(headers.get("reply-to", ""))
            if (original.get("id") != parent["message_id"] or original.get("threadId") != parent["thread_id"]
                    or set(original.get("labelIds", [])).intersection({"SENT", "DRAFT", "TRASH", "SPAM"})
                    or _addresses(headers.get("from", "")) != [parent["sender"]]
                    or (reply_to and reply_to != [parent["sender"]])
                    or headers.get("message-id") != parent["rfc_message_id"] or headers.get("subject") != parent["subject"]):
                raise GmailUnavailable("The original Gmail message no longer matches the approved reply.")
            result = self._request(session, "POST", "/messages/send", json=build_gmail_reply(plan))
            if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", result.get("id", "")):
                raise GmailUnavailable("Gmail did not return a valid sent message ID.")
            return self._receipt(session, plan, result["id"])

    def reconcile(self, plan: dict) -> GmailReceipt | None:
        with self._session() as session:
            self._verify_mailbox(session)
            matches = self._request(session, "GET", "/messages", params={
                "q": f"in:sent rfc822msgid:{plan['outbound_message_id']}", "maxResults": 2,
            }).get("messages", [])
            if not matches:
                return None
            if len(matches) != 1 or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", matches[0].get("id", "")):
                raise GmailUnavailable("The sent reply could not be uniquely identified.")
            return self._receipt(session, plan, matches[0]["id"])
