from collections.abc import Collection
from datetime import UTC
from uuid import UUID

from sqlalchemy import ColumnElement, Select, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.modules.vehicles.domain.errors import VinAlreadyRegisteredError
from app.modules.vehicles.domain.vehicle import Vehicle, VehicleSearch
from app.modules.vehicles.infrastructure.models import VehicleModel
from app.shared.domain.pagination import Page

_VIN_CONSTRAINT = "uq_vehicles_vin"


def _to_domain(model: VehicleModel) -> Vehicle:
    return Vehicle(
        id=model.id,
        customer_id=model.customer_id,
        brand=model.brand,
        model=model.model,
        type=model.type,
        color=model.color,
        plates=model.plates,
        vin=model.vin,
        engine_number=model.engine_number,
        created_at=model.created_at.astimezone(UTC),
    )


def _violated_constraint(error: IntegrityError) -> str | None:
    diagnostics = getattr(error.orig, "diag", None)
    return getattr(diagnostics, "constraint_name", None)


def _matches(criteria: VehicleSearch) -> ColumnElement[bool]:
    """The SQL form of `VehicleSearch.matches`."""
    clauses = [(VehicleModel.brand + " " + VehicleModel.model).icontains(criteria.text, autoescape=True)]
    if criteria.code is not None:
        clauses.append(VehicleModel.plates.contains(criteria.code, autoescape=True))
        clauses.append(VehicleModel.vin.contains(criteria.code, autoescape=True))
    return or_(*clauses)


class SqlAlchemyVehicleRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def _one(self, statement: Select[VehicleModel]) -> VehicleModel | None:
        # Always read the row again: another request may have changed it since this session saw it.
        return self._session.scalars(statement.execution_options(populate_existing=True)).one_or_none()

    def _flush(self) -> None:
        try:
            self._session.flush()
        except IntegrityError as error:
            if _violated_constraint(error) == _VIN_CONSTRAINT:
                raise VinAlreadyRegisteredError from error
            raise

    def add(self, vehicle: Vehicle) -> None:
        self._session.add(
            VehicleModel(
                id=vehicle.id,
                customer_id=vehicle.customer_id,
                brand=vehicle.brand,
                model=vehicle.model,
                type=vehicle.type,
                color=vehicle.color,
                plates=vehicle.plates,
                vin=vehicle.vin,
                engine_number=vehicle.engine_number,
                created_at=vehicle.created_at,
            )
        )
        self._flush()

    def update(self, vehicle: Vehicle) -> None:
        model = self._one(select(VehicleModel).where(VehicleModel.id == vehicle.id))
        assert model is not None, "update() is called for a vehicle that was just read"
        model.customer_id = vehicle.customer_id
        model.brand = vehicle.brand
        model.model = vehicle.model
        model.type = vehicle.type
        model.color = vehicle.color
        model.plates = vehicle.plates
        model.vin = vehicle.vin
        model.engine_number = vehicle.engine_number
        self._flush()

    def get(self, vehicle_id: UUID) -> Vehicle | None:
        model = self._one(select(VehicleModel).where(VehicleModel.id == vehicle_id))
        return _to_domain(model) if model else None

    def get_for_update(self, vehicle_id: UUID) -> Vehicle | None:
        model = self._one(select(VehicleModel).where(VehicleModel.id == vehicle_id).with_for_update())
        return _to_domain(model) if model else None

    def get_many(self, vehicle_ids: Collection[UUID]) -> list[Vehicle]:
        if not vehicle_ids:
            return []
        statement = select(VehicleModel).where(VehicleModel.id.in_(vehicle_ids))
        return [
            _to_domain(model) for model in self._session.scalars(statement.execution_options(populate_existing=True))
        ]

    def ids_with_plates(self, code: str) -> list[UUID]:
        return list(
            self._session.scalars(select(VehicleModel.id).where(VehicleModel.plates.contains(code, autoescape=True)))
        )

    def search(
        self, customer_id: UUID | None, criteria: VehicleSearch | None, limit: int, offset: int
    ) -> Page[Vehicle]:
        conditions: list[ColumnElement[bool]] = []
        if customer_id is not None:
            conditions.append(VehicleModel.customer_id == customer_id)
        if criteria is not None:
            conditions.append(_matches(criteria))
        total = self._session.scalar(select(func.count()).select_from(VehicleModel).where(*conditions)) or 0
        statement = (
            select(VehicleModel)
            .where(*conditions)
            .order_by(func.lower(VehicleModel.brand), func.lower(VehicleModel.model), VehicleModel.id)
            .limit(limit)
            .offset(offset)
        )
        rows = self._session.scalars(statement.execution_options(populate_existing=True))
        return Page(items=[_to_domain(model) for model in rows], total=total)
