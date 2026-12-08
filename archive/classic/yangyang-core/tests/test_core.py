import sys
import unittest
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from yangyang_core import (  # noqa: E402
    BudgetExceededError,
    ModelRouter,
    ModelSpec,
    UsageLedger,
)


class ModelRouterTests(unittest.TestCase):
    def setUp(self):
        self.models = [
            ModelSpec("local-small", "local", True),
            ModelSpec(
                "paid-strong", "example", False,
                Decimal("2"), Decimal("8")
            ),
            ModelSpec("disabled-free", "example", True, enabled=False),
        ]
        self.router = ModelRouter(self.models)

    def test_free_models_are_default(self):
        self.assertEqual(
            [m.model_id for m in self.router.available()],
            ["local-small"],
        )

    def test_paid_model_requires_explicit_opt_in(self):
        with self.assertRaises(LookupError):
            self.router.select("paid-strong")
        self.assertEqual(
            self.router.select("paid-strong", allow_paid=True).model_id,
            "paid-strong",
        )

    def test_disabled_models_never_appear(self):
        self.assertNotIn("disabled-free", [m.model_id for m in self.router.available(True)])

    def test_cost_estimate(self):
        model = self.models[1]
        self.assertEqual(
            model.estimate_cost(1_000_000, 500_000),
            Decimal("6"),
        )

    def test_negative_token_counts_rejected(self):
        with self.assertRaises(ValueError):
            self.models[0].estimate_cost(-1, 0)


class UsageLedgerTests(unittest.TestCase):
    def test_paid_usage_requires_permission(self):
        ledger = UsageLedger(Decimal("1"))
        with self.assertRaises(PermissionError):
            ledger.authorize(Decimal("0.1"), is_free_tier=False)

    def test_budget_ceiling(self):
        ledger = UsageLedger(Decimal("0.5"))
        ledger.record(Decimal("0.4"), is_free_tier=False)
        ledger.authorize(Decimal("0.1"), is_free_tier=False, allow_paid=True)
        with self.assertRaises(BudgetExceededError):
            ledger.authorize(Decimal("0.1001"), is_free_tier=False, allow_paid=True)

    def test_free_usage_does_not_consume_paid_budget(self):
        ledger = UsageLedger(Decimal("0"))
        ledger.authorize(Decimal("0"), is_free_tier=True)
        ledger.record(Decimal("0"), is_free_tier=True)
        self.assertEqual(ledger.spent_usd, Decimal("0"))


if __name__ == "__main__":
    unittest.main()
