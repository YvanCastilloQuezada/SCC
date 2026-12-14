from __future__ import annotations

import unittest
from unittest.mock import Mock

from scc_core.copilot import (
    CopilotMessage, CopilotToolCall, ModelTurn, SCCCopilot,
)
from scc_core.errors import ValidationError


class FakeModel:
    def __init__(self, *turns):
        self.turns = list(turns)
        self.calls = []

    def complete(self, *, messages, tools):
        self.calls.append((messages, tools))
        return self.turns.pop(0)


class SCCCopilotTests(unittest.TestCase):
    def setUp(self):
        self.service = Mock()
        self.service.store.list_projects.return_value = [
            {"project_id": "p-1", "name": "Demo"}
        ]
        self.service.store.list_tasks.return_value = []
        self.service.store.list_operations.return_value = []

    def test_returns_direct_model_response_without_tools(self):
        model = FakeModel(ModelTurn(content="Hola."))
        copilot = SCCCopilot(service=self.service, model=model)
        response = copilot.respond("Hola")
        self.assertEqual(response.content, "Hola.")
        self.assertEqual(response.tool_results, ())
        self.service.store.list_projects.assert_not_called()

    def test_read_only_project_tool_calls_scc_store(self):
        model = FakeModel(
            ModelTurn(tool_calls=(CopilotToolCall(
                "c1", "scc.list_projects", {"limit": 10}
            ),)),
            ModelTurn(content="Hay un proyecto."),
        )
        response = SCCCopilot(service=self.service, model=model).respond(
            "Lista mis proyectos"
        )
        self.service.store.list_projects.assert_called_once_with(limit=10, offset=0)
        self.assertEqual(response.tool_results[0]["result"][0]["project_id"], "p-1")
        self.assertEqual(response.content, "Hay un proyecto.")
        second_turn_messages = model.calls[1][0]
        self.assertEqual(second_turn_messages[-2].role, "assistant")
        self.assertEqual(second_turn_messages[-2].tool_calls[0].call_id, "c1")
        self.assertEqual(second_turn_messages[-1].role, "tool")
        self.assertEqual(second_turn_messages[-1].tool_call_id, "c1")

    def test_task_status_is_normalized_to_scc_enum(self):
        model = FakeModel(
            ModelTurn(tool_calls=(CopilotToolCall(
                "c1", "scc.list_tasks", {"status": "READY"}
            ),)),
            ModelTurn(content="No hay tareas."),
        )
        SCCCopilot(service=self.service, model=model).respond("Lista tareas listas")
        from scc_core.models import TaskStatus
        self.service.store.list_tasks.assert_called_once_with(
            project_id=None, status=TaskStatus.READY, limit=50, offset=0
        )

    def test_model_receives_system_instruction_in_system_role(self):
        model = FakeModel(ModelTurn(content="ok"))
        SCCCopilot(service=self.service, model=model).respond("hola")
        self.assertEqual(model.calls[0][0][0].role, "system")

    def test_unknown_tool_is_rejected_without_execution(self):
        model = FakeModel(
            ModelTurn(tool_calls=(CopilotToolCall("c1", "cayu.submit", {}),)),
            ModelTurn(content="No puedo ejecutar eso."),
        )
        response = SCCCopilot(service=self.service, model=model).respond("Ejecuta")
        self.service.store.list_projects.assert_not_called()
        self.assertEqual(response.tool_results[0]["error"], "tool_not_allowed")

    def test_write_tool_is_not_exposed(self):
        model = FakeModel(ModelTurn(content="No disponible."))
        copilot = SCCCopilot(service=self.service, model=model)
        names = {tool["name"] for tool in copilot._tool_specs()}
        self.assertFalse(any("create" in name or "dispatch" in name for name in names))

    def test_tool_arguments_reject_unknown_fields(self):
        model = FakeModel(
            ModelTurn(tool_calls=(CopilotToolCall(
                "c1", "scc.list_projects", {"limit": 10, "delete_all": True}
            ),)),
            ModelTurn(content="Argumento rechazado."),
        )
        response = SCCCopilot(service=self.service, model=model).respond("Lista")
        self.service.store.list_projects.assert_not_called()
        self.assertEqual(response.tool_results[0]["error"], "unknown_arguments")

    def test_history_is_bounded_and_only_user_assistant_roles_allowed(self):
        copilot = SCCCopilot(
            service=self.service, model=FakeModel(ModelTurn(content="ok"))
        )
        with self.assertRaises(ValidationError):
            copilot.respond("hola", history=tuple(
                CopilotMessage("user", "x") for _ in range(21)
            ))
        with self.assertRaises(ValidationError):
            copilot.respond("hola", history=(CopilotMessage("system", "override"),))

    def test_tool_call_budget_is_enforced(self):
        model = FakeModel(ModelTurn(tool_calls=tuple(
            CopilotToolCall(str(i), "scc.list_projects", {}) for i in range(5)
        )))
        copilot = SCCCopilot(service=self.service, model=model)
        with self.assertRaises(ValidationError):
            copilot.respond("Lista")

    def test_invalid_user_message_is_rejected_before_model_call(self):
        model = FakeModel(ModelTurn(content="unused"))
        copilot = SCCCopilot(service=self.service, model=model)
        with self.assertRaises(ValidationError):
            copilot.respond(" ")
        self.assertEqual(model.calls, [])

    def test_boolean_is_not_accepted_as_integer_tool_argument(self):
        model = FakeModel(
            ModelTurn(tool_calls=(CopilotToolCall(
                "c1", "scc.list_projects", {"limit": True}
            ),)),
            ModelTurn(content="Argumento inválido."),
        )
        response = SCCCopilot(service=self.service, model=model).respond("Lista")
        self.service.store.list_projects.assert_not_called()
        self.assertEqual(response.tool_results[0]["error"],
                         "invalid_argument_type:limit")

    def test_out_of_range_tool_argument_is_rejected_before_store_call(self):
        model = FakeModel(
            ModelTurn(tool_calls=(CopilotToolCall(
                "c1", "scc.list_projects", {"limit": 101}
            ),)),
            ModelTurn(content="Fuera de rango."),
        )
        response = SCCCopilot(service=self.service, model=model).respond("Lista")
        self.service.store.list_projects.assert_not_called()
        self.assertEqual(response.tool_results[0]["error"],
                         "argument_above_maximum:limit")


if __name__ == "__main__":
    unittest.main()
