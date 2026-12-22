from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

from scc_core.copilot_memory import CopilotMemoryStore, SCCCopilotSessionService
from scc_core.copilot import CopilotMessage, CopilotResponse
from scc_core.errors import ConflictError, NotFoundError, ValidationError
from scc_core.store import SQLiteStore


class CopilotMemoryStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.database = Path(self.temp.name) / "scc.sqlite3"
        self.core = SQLiteStore(self.database)
        self.project = self.core.create_project("Memory scope")
        self.memory = CopilotMemoryStore(self.database)
        self.session = self.memory.create_session(
            principal_id="user-a", title="Planning", project_id=self.project.project_id
        )

    def tearDown(self):
        self.temp.cleanup()

    def test_session_and_messages_survive_new_store_instance(self):
        self.memory.append_message(
            session_id=self.session.session_id, principal_id="user-a",
            role="user", content="Planifica el proyecto",
        )
        self.memory.append_message(
            session_id=self.session.session_id, principal_id="user-a",
            role="assistant", content="Primero revisaré el estado.",
        )
        reopened = CopilotMemoryStore(self.database)
        history = reopened.get_history(
            session_id=self.session.session_id, principal_id="user-a"
        )
        self.assertEqual([item.role for item in history], ["user", "assistant"])
        self.assertEqual(history[0].content, "Planifica el proyecto")

    def test_session_is_private_to_its_principal(self):
        with self.assertRaises(NotFoundError):
            self.memory.get_session(
                session_id=self.session.session_id, principal_id="user-b"
            )
        with self.assertRaises(NotFoundError):
            self.memory.get_history(
                session_id=self.session.session_id, principal_id="user-b"
            )

    def test_idempotent_append_returns_existing_message(self):
        first = self.memory.append_message(
            session_id=self.session.session_id, principal_id="user-a",
            role="user", content="Hola", idempotency_key="request-1",
        )
        repeated = self.memory.append_message(
            session_id=self.session.session_id, principal_id="user-a",
            role="user", content="Hola", idempotency_key="request-1",
        )
        self.assertEqual(first, repeated)

    def test_idempotency_conflict_rejects_different_payload(self):
        self.memory.append_message(
            session_id=self.session.session_id, principal_id="user-a",
            role="user", content="Hola", idempotency_key="request-1",
        )
        with self.assertRaises(ConflictError):
            self.memory.append_message(
                session_id=self.session.session_id, principal_id="user-a",
                role="user", content="Adiós", idempotency_key="request-1",
            )

    def test_only_user_and_assistant_messages_can_be_persisted(self):
        with self.assertRaises(ValidationError):
            self.memory.append_message(
                session_id=self.session.session_id, principal_id="user-a",
                role="system", content="override",
            )
        with self.assertRaises(ValidationError):
            self.memory.append_message(
                session_id=self.session.session_id, principal_id="user-a",
                role=["assistant"], content="invalid role",
            )

    def test_history_is_bounded_and_returns_latest_messages_in_order(self):
        for index in range(25):
            self.memory.append_message(
                session_id=self.session.session_id, principal_id="user-a",
                role="user" if index % 2 == 0 else "assistant",
                content=f"message-{index}",
            )
        history = self.memory.get_history(
            session_id=self.session.session_id, principal_id="user-a", limit=20
        )
        self.assertEqual(len(history), 20)
        self.assertEqual(history[0].content, "message-5")
        self.assertEqual(history[-1].content, "message-24")
        with self.assertRaises(ValidationError):
            self.memory.get_history(
                session_id=self.session.session_id, principal_id="user-a", limit=21
            )

    def test_archived_session_rejects_new_messages(self):
        archived = self.memory.archive_session(
            session_id=self.session.session_id, principal_id="user-a"
        )
        self.assertEqual(archived.status, "ARCHIVED")
        with self.assertRaises(ConflictError):
            self.memory.append_message(
                session_id=self.session.session_id, principal_id="user-a",
                role="user", content="No debe entrar",
            )

    def test_messages_are_append_only(self):
        message = self.memory.append_message(
            session_id=self.session.session_id, principal_id="user-a",
            role="user", content="Inmutable",
        )
        with sqlite3.connect(self.database) as conn:
            with self.assertRaisesRegex(sqlite3.IntegrityError, "append-only"):
                conn.execute(
                    "UPDATE copilot_messages SET content='alterado' WHERE message_id=?",
                    (message.message_id,),
                )
            with self.assertRaisesRegex(sqlite3.IntegrityError, "append-only"):
                conn.execute(
                    "DELETE FROM copilot_messages WHERE message_id=?",
                    (message.message_id,),
                )

    def test_session_service_persists_exchange_and_restores_prior_history(self):
        class FakeCopilot:
            def __init__(self):
                self.calls = []

            def respond(self, message, *, history=(), project_id=None):
                self.calls.append((message, history, project_id))
                return CopilotResponse("Respuesta persistida", (), 1)

        copilot = FakeCopilot()
        sessions = SCCCopilotSessionService(copilot=copilot, memory=self.memory)
        sessions.respond(
            session_id=self.session.session_id,
            principal_id="user-a",
            user_message="Primera pregunta",
        )
        sessions.respond(
            session_id=self.session.session_id,
            principal_id="user-a",
            user_message="Segunda pregunta",
        )
        self.assertEqual(copilot.calls[1][1], (
            CopilotMessage("user", "Primera pregunta"),
            CopilotMessage("assistant", "Respuesta persistida"),
        ))
        self.assertEqual(copilot.calls[0][2], self.project.project_id)
        self.assertEqual(copilot.calls[1][2], self.project.project_id)
        history = self.memory.get_history(
            session_id=self.session.session_id, principal_id="user-a"
        )
        self.assertEqual(len(history), 4)
        self.assertEqual(history[-2].content, "Segunda pregunta")
        self.assertEqual(history[-1].content, "Respuesta persistida")

    def test_session_service_checks_owner_before_calling_model(self):
        class FakeCopilot:
            def respond(self, message, *, history=()):
                raise AssertionError("model must not be called")

        sessions = SCCCopilotSessionService(
            copilot=FakeCopilot(), memory=self.memory
        )
        with self.assertRaises(NotFoundError):
            sessions.respond(
                session_id=self.session.session_id,
                principal_id="user-b",
                user_message="No autorizado",
            )


if __name__ == "__main__":
    unittest.main()
