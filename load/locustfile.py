"""What the workshop does on a busy day, for Locust. Run it with `scripts/load_test.py`.

`Staff` lists, opens orders and works on them; `Customer` follows the private link.
"""

import os
import random
from typing import Any
from uuid import uuid4

from locust import HttpUser, between, events, task
from locust.env import Environment

API = "/api/v1"
PASSWORD = os.environ["LOAD_PASSWORD"]
EMAIL = os.environ["LOAD_EMAIL"]
MAX_P95_MS = float(os.environ.get("LOAD_MAX_P95_MS", "800"))

# The links that exist so far, for the customers to open.
links: list[str] = []
# What broke in this file rather than in the API: it would leave the users doing nothing.
broken: list[BaseException] = []


class Staff(HttpUser):
    weight = 3
    wait_time = between(0.2, 1)
    order = ""

    def on_start(self) -> None:
        self.client.post(f"{API}/auth/login", json={"email": EMAIL, "password": PASSWORD})
        self.receive_vehicle()

    def _post(self, path: str, body: dict[str, Any], name: str) -> dict[str, Any]:
        with self.client.post(f"{API}{path}", json=body, name=name, catch_response=True) as answer:
            if not answer.ok:
                answer.failure(f"{answer.status_code}: {answer.text[:200]}")
                return {}
            answer.success()
            created: dict[str, Any] = answer.json()
            return created

    @task(1)
    def receive_vehicle(self) -> None:
        tag = uuid4().hex[:8]
        customer = self._post("/customers", {"name": f"Customer {tag}", "phone": "5551234567"}, "create customer")
        if not customer:
            return
        vehicle = {"customer_id": customer["id"], "brand": "Nissan", "model": "Versa", "plates": tag[:7].upper()}
        created = self._post("/vehicles", vehicle, "create vehicle")
        if not created:
            return
        order = self._post("/orders", {"customer_id": customer["id"], "vehicle_id": created["id"]}, "create order")
        if not order:
            return
        self.order = order["id"]
        shared = self._post(f"/orders/{self.order}/tracking-link", {}, "generate link")
        if shared:
            links.append(shared["tracking_link"]["url"].rsplit("/", 1)[-1])

    @task(3)
    def add_work(self) -> None:
        if self.order:
            work = {"kind": "labor", "description": "Paint the door", "unit_price_cents": 10_000}
            self._post(f"/orders/{self.order}/work-items", work, "add work")

    @task(2)
    def take_payment(self) -> None:
        if self.order:
            payment = {"method": "cash", "amount_cents": 100, "request_id": str(uuid4())}
            self._post(f"/orders/{self.order}/payments", payment, "add payment")

    @task(6)
    def list_orders(self) -> None:
        self.client.get(f"{API}/orders", name="list orders")

    @task(3)
    def search_customers(self) -> None:
        self.client.get(f"{API}/customers", params={"q": random.choice("abcdef")}, name="search customers")  # noqa: S311

    @task(6)
    def open_order(self) -> None:
        if self.order:
            self.client.get(f"{API}/orders/{self.order}", name="open order")


class Customer(HttpUser):
    weight = 1
    wait_time = between(0.5, 2)

    @task
    def follow_vehicle(self) -> None:
        if links:
            self.client.get(f"{API}/tracking/{random.choice(links)}", name="open link")  # noqa: S311


def remember(exception: BaseException, **_: object) -> None:
    broken.append(exception)


def decide(environment: Environment, **_: object) -> None:
    """One failed request, or a slow 95th percentile, fails the run."""
    total = environment.stats.total
    p95 = total.get_response_time_percentile(0.95) or 0
    passed = not broken and total.num_requests > 0 and total.num_failures == 0 and p95 <= MAX_P95_MS
    print(f"{total.num_requests} requests, {total.num_failures} failed, p95 {p95:.0f} ms (limit {MAX_P95_MS:.0f})")
    environment.process_exit_code = 0 if passed else 1


events.user_error.add_listener(remember)  # type: ignore[no-untyped-call]
events.quitting.add_listener(decide)  # type: ignore[no-untyped-call]
