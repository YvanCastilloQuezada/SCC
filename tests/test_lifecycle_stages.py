from __future__ import annotations

import unittest

from scc_core.errors import ValidationError
from scc_core.lifecycle_stages import LIFECYCLE_STAGE_IDS, require_lifecycle_stage_id


class LifecycleStageContractTests(unittest.TestCase):
    def test_contract_contains_exactly_the_nine_general_lifecycle_stage_ids(self):
        self.assertEqual(
            LIFECYCLE_STAGE_IDS,
            frozenset({
                "RECEPCION_CONTINUIDAD",
                "INVESTIGACION_CLASIFICACION",
                "DEFINICION",
                "PLANIFICACION",
                "PREPARACION_ENCARGO",
                "EJECUCION",
                "SUPERVISION_VERIFICACION",
                "ACEPTACION_ENTREGA",
                "REPLANIFICACION_CONTINUIDAD",
            }),
        )

    def test_contract_accepts_each_canonical_identifier_unchanged(self):
        for stage_id in LIFECYCLE_STAGE_IDS:
            with self.subTest(stage_id=stage_id):
                self.assertEqual(require_lifecycle_stage_id(stage_id), stage_id)

    def test_contract_rejects_route_and_factory_stage_codes(self):
        for value in ("A5", "B3", "DISCOVERY", "TESTING", "GATE_RELEASE", ""):
            with self.subTest(value=value):
                with self.assertRaises(ValidationError):
                    require_lifecycle_stage_id(value)


if __name__ == "__main__":
    unittest.main()
