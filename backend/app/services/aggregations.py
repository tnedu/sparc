from collections import defaultdict
from decimal import Decimal

from sqlalchemy import case, func, select, union
from sqlalchemy.orm import Session, joinedload

from app.models import ActualEntry, Bucket, FiscalMonth, ForecastEntry, Product, ProductBudget, ProductTeamMember, TeamMember
from app.services.access_control import AuthenticatedUser, can_view_product_office, scoped_program_areas, role_capabilities
from app.services.costs import calculate_cost, round_hours
from app.services.fiscal_year import ensure_fiscal_months
from app.services.slugs import product_url_slug, team_member_url_slug


def serialize_product(product: Product, budget_amount: Decimal | float | None = None) -> dict[str, object]:
    budget = product.budget_amount if budget_amount is None else budget_amount
    return {
        "id": product.id,
        "name": product.name,
        "slug": product_url_slug(product),
        "jira_space_key": product.jira_space_key,
        "description": product.description,
        "office": product.office,
        "division": product.division,
        "budget_amount": round(float(budget or 0), 2),
        "is_active": product.is_active,
        "created_at": product.created_at,
        "updated_at": product.updated_at,
    }


def product_budget_amount(db: Session, product_id: int, fiscal_year: int) -> Decimal:
    budget = db.scalar(
        select(ProductBudget.budget_amount).where(
            ProductBudget.product_id == product_id,
            ProductBudget.fiscal_year == fiscal_year,
        )
    )
    return budget or Decimal("0")


def product_budget_map(db: Session, fiscal_year: int) -> dict[int, Decimal]:
    return {
        product_id: budget_amount
        for product_id, budget_amount in db.execute(
            select(ProductBudget.product_id, ProductBudget.budget_amount).where(ProductBudget.fiscal_year == fiscal_year)
        ).all()
    }


def product_role_breakdown(db: Session, product_id: int, fiscal_year: int) -> list[dict[str, object]]:
    """Aggregate a Product's contributor-level Forecasts and Actuals by exact job-role title."""
    totals_by_role: dict[str, dict[str, Decimal]] = defaultdict(
        lambda: {
            "forecast_hours": Decimal("0"),
            "forecast_cost": Decimal("0"),
            "actual_hours": Decimal("0"),
            "actual_cost": Decimal("0"),
        }
    )

    for entry in _forecast_entries(db, fiscal_year, product_id=product_id):
        role = _display_role(entry.team_member.role)
        totals = totals_by_role[role]
        totals["forecast_hours"] += entry.hours
        totals["forecast_cost"] += Decimal(str(calculate_cost(entry.hours, entry.team_member.bill_rate)))

    for entry in _actual_entries(db, fiscal_year, product_id=product_id):
        role = _display_role(entry.team_member.role)
        totals = totals_by_role[role]
        totals["actual_hours"] += entry.hours
        totals["actual_cost"] += Decimal(str(calculate_cost(entry.hours, entry.team_member.bill_rate)))

    return [
        {
            "role": role,
            "forecast_hours": round_hours(totals["forecast_hours"]),
            "forecast_cost": round(float(totals["forecast_cost"]), 2),
            "actual_hours": round_hours(totals["actual_hours"]),
            "actual_cost": round(float(totals["actual_cost"]), 2),
            "variance_hours": round_hours(totals["actual_hours"] - totals["forecast_hours"]),
            "variance_cost": round(float(totals["actual_cost"] - totals["forecast_cost"]), 2),
        }
        for role, totals in sorted(
            totals_by_role.items(),
            key=lambda item: (-item[1]["forecast_cost"], -item[1]["actual_cost"], item[0].lower()),
        )
    ]


def _display_role(role: str | None) -> str:
    return role.strip() if role and role.strip() else "Unspecified Role"


def serialize_team_member(member: TeamMember, *, can_view_rates: bool = True) -> dict[str, object]:
    return {
        "id": member.id,
        "staff_id": member.staff_id,
        "name": member.name,
        "slug": team_member_url_slug(member),
        "role": member.role,
        "team": member.team,
        "bill_rate": round_hours(member.bill_rate) if can_view_rates else None,
        "employment_type": member.employment_type,
        "contracting_company": member.contracting_company,
        "status": member.status,
        "created_at": member.created_at,
        "updated_at": member.updated_at,
    }


def serialize_month(month: FiscalMonth) -> dict[str, object]:
    return {
        "id": month.id,
        "fiscal_year": month.fiscal_year,
        "sequence": month.sequence,
        "label": month.label,
        "calendar_year": month.calendar_year,
        "calendar_month": month.calendar_month,
    }


def _forecast_entries(
    db: Session,
    fiscal_year: int,
    product_id: int | None = None,
    product_ids: set[int] | None = None,
    month_sequence: int | None = None,
) -> list[ForecastEntry]:
    statement = (
        select(ForecastEntry)
        .join(ForecastEntry.fiscal_month)
        .options(
            joinedload(ForecastEntry.product),
            joinedload(ForecastEntry.team_member),
            joinedload(ForecastEntry.bucket),
            joinedload(ForecastEntry.fiscal_month),
        )
        .where(FiscalMonth.fiscal_year == fiscal_year)
    )
    if product_id is not None:
        statement = statement.where(ForecastEntry.product_id == product_id)
    if product_ids is not None:
        if not product_ids:
            return []
        statement = statement.where(ForecastEntry.product_id.in_(product_ids))
    if month_sequence is not None:
        statement = statement.where(FiscalMonth.sequence == month_sequence)
    return list(db.scalars(statement))


def _actual_entries(
    db: Session,
    fiscal_year: int,
    product_id: int | None = None,
    product_ids: set[int] | None = None,
    month_sequence: int | None = None,
) -> list[ActualEntry]:
    statement = (
        select(ActualEntry)
        .join(ActualEntry.fiscal_month)
        .options(
            joinedload(ActualEntry.product),
            joinedload(ActualEntry.team_member),
            joinedload(ActualEntry.bucket),
            joinedload(ActualEntry.fiscal_month),
        )
        .where(FiscalMonth.fiscal_year == fiscal_year)
    )
    if product_id is not None:
        statement = statement.where(ActualEntry.product_id == product_id)
    if product_ids is not None:
        if not product_ids:
            return []
        statement = statement.where(ActualEntry.product_id.in_(product_ids))
    if month_sequence is not None:
        statement = statement.where(FiscalMonth.sequence == month_sequence)
    return list(db.scalars(statement))


def _metric_totals(forecasts: list[ForecastEntry], actuals: list[ActualEntry]) -> dict[str, float]:
    forecast_hours = sum((entry.hours for entry in forecasts), Decimal("0"))
    actual_hours = sum((entry.hours for entry in actuals), Decimal("0"))
    forecast_cost = sum(calculate_cost(entry.hours, entry.team_member.bill_rate) for entry in forecasts)
    actual_cost = sum(calculate_cost(entry.hours, entry.team_member.bill_rate) for entry in actuals)

    return {
        "forecasted_hours": round_hours(forecast_hours),
        "forecasted_cost": round(forecast_cost, 2),
        "fytd_hours": round_hours(actual_hours),
        "fytd_cost": round(actual_cost, 2),
        "remaining_hours": round_hours(forecast_hours - actual_hours),
        "remaining_cost": round(forecast_cost - actual_cost, 2),
        "variance_hours": round_hours(actual_hours - forecast_hours),
        "variance_cost": round(actual_cost - forecast_cost, 2),
    }


def _budget_metrics(budget_amount: Decimal | float, projected_spend: Decimal | float) -> dict[str, float]:
    budget = Decimal(str(budget_amount or 0))
    projected = Decimal(str(projected_spend or 0))
    return {
        "budget_amount": round(float(budget), 2),
        "projected_spend": round(float(projected), 2),
        "budget_remaining": round(float(budget - projected), 2),
        "budget_utilization_percent": round(float((projected / budget * 100) if budget else Decimal("0")), 1),
    }


def _aggregate_dashboard_entries(
    db: Session,
    entry_model: type[ForecastEntry] | type[ActualEntry],
    fiscal_year: int,
    *,
    dimensions: tuple[object, ...],
    product_ids: set[int] | None = None,
    month_sequence: int | None = None,
) -> list[tuple[object, ...]]:
    statement = (
        select(
            *dimensions,
            func.coalesce(func.sum(entry_model.hours), 0).label("hours"),
            func.coalesce(func.sum(func.round(entry_model.hours * TeamMember.bill_rate, 2)), 0).label("cost"),
            func.count(func.distinct(case((entry_model.hours > 0, entry_model.team_member_id)))).label("resource_count"),
        )
        .select_from(entry_model)
        .join(entry_model.fiscal_month)
        .join(entry_model.team_member)
        .where(FiscalMonth.fiscal_year == fiscal_year)
    )
    if product_ids is not None:
        if not product_ids:
            return []
        statement = statement.where(entry_model.product_id.in_(product_ids))
    if month_sequence is not None:
        statement = statement.where(FiscalMonth.sequence == month_sequence)
    return list(db.execute(statement.group_by(*dimensions)).all())


def _dashboard_member_counts(
    db: Session,
    fiscal_year: int,
    product_ids: set[int] | None,
    month_sequence: int | None,
) -> dict[int, int]:
    forecast_members = (
        select(ForecastEntry.product_id.label("product_id"), ForecastEntry.team_member_id.label("team_member_id"))
        .join(ForecastEntry.fiscal_month)
        .where(FiscalMonth.fiscal_year == fiscal_year)
    )
    actual_members = (
        select(ActualEntry.product_id.label("product_id"), ActualEntry.team_member_id.label("team_member_id"))
        .join(ActualEntry.fiscal_month)
        .where(FiscalMonth.fiscal_year == fiscal_year)
    )
    if product_ids is not None:
        if not product_ids:
            return {}
        forecast_members = forecast_members.where(ForecastEntry.product_id.in_(product_ids))
        actual_members = actual_members.where(ActualEntry.product_id.in_(product_ids))
    if month_sequence is not None:
        forecast_members = forecast_members.where(FiscalMonth.sequence == month_sequence)
        actual_members = actual_members.where(FiscalMonth.sequence == month_sequence)

    assigned_members = select(
        ProductTeamMember.product_id.label("product_id"),
        ProductTeamMember.team_member_id.label("team_member_id"),
    ).where(ProductTeamMember.status == "active")
    if product_ids is not None:
        assigned_members = assigned_members.where(ProductTeamMember.product_id.in_(product_ids))

    unique_members = union(forecast_members, actual_members, assigned_members).subquery()
    return {
        product_id: count
        for product_id, count in db.execute(
            select(unique_members.c.product_id, func.count()).group_by(unique_members.c.product_id)
        ).all()
    }


def _decimal_number(value: object) -> Decimal:
    if isinstance(value, Decimal):
        return value
    return Decimal(str(value or 0))


def dashboard_products(
    db: Session,
    fiscal_year: int,
    month_sequence: int | None = None,
    user: AuthenticatedUser | None = None,
    *,
    redact_for_user: bool = True,
) -> list[dict[str, object]]:
    product_scope = _product_scope_ids(db, user)
    if product_scope is not None and not product_scope:
        return []

    product_statement = select(Product).order_by(Product.name)
    if product_scope is not None:
        product_statement = product_statement.where(Product.id.in_(product_scope))
    products = db.scalars(product_statement).all()
    buckets = db.scalars(select(Bucket).order_by(Bucket.id)).all()
    budgets = product_budget_map(db, fiscal_year)

    dimensions = (ForecastEntry.product_id, ForecastEntry.bucket_id)
    forecast_rows = _aggregate_dashboard_entries(
        db,
        ForecastEntry,
        fiscal_year,
        dimensions=dimensions,
        product_ids=product_scope,
        month_sequence=month_sequence,
    )
    actual_rows = _aggregate_dashboard_entries(
        db,
        ActualEntry,
        fiscal_year,
        dimensions=(ActualEntry.product_id, ActualEntry.bucket_id),
        product_ids=product_scope,
        month_sequence=month_sequence,
    )

    def indexed(rows: list[tuple[object, ...]]) -> dict[tuple[int, int], tuple[Decimal, Decimal]]:
        return {
            (int(row[0]), int(row[1])): (_decimal_number(row[2]), _decimal_number(row[3]))
            for row in rows
        }

    forecasts_by_product_bucket = indexed(forecast_rows)
    actuals_by_product_bucket = indexed(actual_rows)
    member_counts = _dashboard_member_counts(db, fiscal_year, product_scope, month_sequence)

    rows: list[dict[str, object]] = []
    for product in products:
        bucket_totals = []
        forecast_hours = Decimal("0")
        actual_hours = Decimal("0")
        forecast_cost = Decimal("0")
        actual_cost = Decimal("0")
        for bucket in buckets:
            bucket_forecast_hours, bucket_forecast_cost = forecasts_by_product_bucket.get(
                (product.id, bucket.id), (Decimal("0"), Decimal("0"))
            )
            bucket_actual_hours, bucket_actual_cost = actuals_by_product_bucket.get(
                (product.id, bucket.id), (Decimal("0"), Decimal("0"))
            )
            forecast_hours += bucket_forecast_hours
            actual_hours += bucket_actual_hours
            forecast_cost += bucket_forecast_cost
            actual_cost += bucket_actual_cost
            bucket_totals.append(
                {
                    "bucket_id": bucket.id,
                    "bucket": bucket.name,
                    "bucket_code": bucket.code,
                    "forecast_hours": round_hours(bucket_forecast_hours),
                    "actual_hours": round_hours(bucket_actual_hours),
                    "forecast_cost": round(float(bucket_forecast_cost), 2),
                    "actual_cost": round(float(bucket_actual_cost), 2),
                }
            )

        metrics = {
            "forecasted_hours": round_hours(forecast_hours),
            "forecasted_cost": round(float(forecast_cost), 2),
            "fytd_hours": round_hours(actual_hours),
            "fytd_cost": round(float(actual_cost), 2),
            "remaining_hours": round_hours(forecast_hours - actual_hours),
            "remaining_cost": round(float(forecast_cost - actual_cost), 2),
            "variance_hours": round_hours(actual_hours - forecast_hours),
            "variance_cost": round(float(actual_cost - forecast_cost), 2),
        }
        budget_metrics = _budget_metrics(budgets.get(product.id, Decimal("0")), metrics["forecasted_cost"])
        rows.append(
            {
                "product_id": product.id,
                "product": product.name,
                "product_slug": product_url_slug(product),
                "jira_space_key": product.jira_space_key,
                "team_members": member_counts.get(product.id, 0),
                **budget_metrics,
                **metrics,
                "bucket_totals": bucket_totals,
                "forecast_consumed_percent": round(
                    (metrics["fytd_hours"] / metrics["forecasted_hours"] * 100)
                    if metrics["forecasted_hours"]
                    else 0,
                    1,
                ),
            }
        )
    if not redact_for_user:
        return rows
    _redact_dashboard_product_labor_details(rows, user)
    return _redact_dashboard_product_hours(rows, user)


def dashboard_summary(db: Session, fiscal_year: int, user: AuthenticatedUser | None = None) -> dict[str, object]:
    rows = dashboard_products(db, fiscal_year, user=user, redact_for_user=False)
    return _dashboard_summary_from_products(db, fiscal_year, rows, user)


def _dashboard_summary_from_products(
    db: Session,
    fiscal_year: int,
    rows: list[dict[str, object]],
    user: AuthenticatedUser | None,
) -> dict[str, object]:
    summary = {
        "fiscal_year": fiscal_year,
        "product_count": len(rows),
        "team_member_count": _dashboard_team_member_count(db, fiscal_year, user),
    }
    for key in [
        "budget_amount",
        "projected_spend",
        "budget_remaining",
        "forecasted_hours",
        "forecasted_cost",
        "fytd_hours",
        "fytd_cost",
        "remaining_hours",
        "remaining_cost",
        "variance_hours",
        "variance_cost",
    ]:
        summary[key] = round(sum(float(row[key]) for row in rows), 2)
    summary["budget_utilization_percent"] = round(
        (summary["projected_spend"] / summary["budget_amount"] * 100) if summary["budget_amount"] else 0,
        1,
    )
    _redact_dashboard_summary_labor_details(summary, user)
    return _redact_dashboard_summary_hours(summary, user)


def dashboard_overview(
    db: Session,
    fiscal_year: int,
    month_sequence: int | None = None,
    user: AuthenticatedUser | None = None,
) -> dict[str, object]:
    products = dashboard_products(db, fiscal_year, month_sequence, user, redact_for_user=False)
    full_year_products = products if month_sequence is None else dashboard_products(
        db,
        fiscal_year,
        user=user,
        redact_for_user=False,
    )
    summary = _dashboard_summary_from_products(db, fiscal_year, full_year_products, user)
    _redact_dashboard_product_labor_details(products, user)
    _redact_dashboard_product_hours(products, user)
    return {
        "summary": summary,
        "products": products,
        "work_types": dashboard_work_type_breakdown(db, fiscal_year, month_sequence, user),
        "labor_mix": dashboard_labor_mix(db, fiscal_year, month_sequence, user),
    }


def dashboard_work_type_breakdown(
    db: Session,
    fiscal_year: int,
    month_sequence: int | None = None,
    user: AuthenticatedUser | None = None,
) -> list[dict[str, object]]:
    buckets = db.scalars(select(Bucket).order_by(Bucket.id)).all()
    product_scope = _product_scope_ids(db, user)
    forecast_by_bucket = {
        int(row[0]): (_decimal_number(row[1]), _decimal_number(row[2]))
        for row in _aggregate_dashboard_entries(
            db,
            ForecastEntry,
            fiscal_year,
            dimensions=(ForecastEntry.bucket_id,),
            product_ids=product_scope,
            month_sequence=month_sequence,
        )
    }
    actual_by_bucket = {
        int(row[0]): (_decimal_number(row[1]), _decimal_number(row[2]))
        for row in _aggregate_dashboard_entries(
            db,
            ActualEntry,
            fiscal_year,
            dimensions=(ActualEntry.bucket_id,),
            product_ids=product_scope,
            month_sequence=month_sequence,
        )
    }

    rows = [
        {
            "bucket_id": bucket.id,
            "bucket": bucket.name,
            "bucket_code": bucket.code,
            "forecast_hours": round_hours(forecast_by_bucket.get(bucket.id, (Decimal("0"), Decimal("0")))[0]),
            "actual_hours": round_hours(actual_by_bucket.get(bucket.id, (Decimal("0"), Decimal("0")))[0]),
            "forecast_cost": round(float(forecast_by_bucket.get(bucket.id, (Decimal("0"), Decimal("0")))[1]), 2),
            "actual_cost": round(float(actual_by_bucket.get(bucket.id, (Decimal("0"), Decimal("0")))[1]), 2),
        }
        for bucket in buckets
    ]
    return _redact_dashboard_work_type_hours(rows, user)


def _aggregate_labor_dimension(
    db: Session,
    entry_model: type[ForecastEntry] | type[ActualEntry],
    fiscal_year: int,
    product_scope: set[int] | None,
    month_sequence: int | None,
    dimension: object,
) -> dict[str, dict[str, Decimal | int]]:
    return {
        str(row[0] or "Unspecified"): {
            "hours": _decimal_number(row[1]),
            "cost": _decimal_number(row[2]),
            "resource_count": int(row[3]),
        }
        for row in _aggregate_dashboard_entries(
            db,
            entry_model,
            fiscal_year,
            dimensions=(dimension,),
            product_ids=product_scope,
            month_sequence=month_sequence,
        )
    }


def _combined_labor_dimension_rows(
    dimension_name: str,
    forecast: dict[str, dict[str, Decimal | int]],
    actual: dict[str, dict[str, Decimal | int]],
) -> list[dict[str, object]]:
    rows = []
    for label in set(forecast) | set(actual):
        forecast_values = forecast.get(label, {"hours": Decimal("0"), "cost": Decimal("0"), "resource_count": 0})
        actual_values = actual.get(label, {"hours": Decimal("0"), "cost": Decimal("0"), "resource_count": 0})
        row = {
            dimension_name: label,
            "forecast_hours": round_hours(forecast_values["hours"]),
            "actual_hours": round_hours(actual_values["hours"]),
            "forecast_cost": round(float(forecast_values["cost"]), 2),
            "actual_cost": round(float(actual_values["cost"]), 2),
            "forecast_resource_count": int(forecast_values["resource_count"]),
            "actual_resource_count": int(actual_values["resource_count"]),
        }
        if row["forecast_hours"] or row["actual_hours"] or row["forecast_resource_count"] or row["actual_resource_count"]:
            rows.append(row)
    return sorted(
        rows,
        key=lambda row: (row["forecast_resource_count"], row["forecast_hours"], row["actual_hours"]),
        reverse=True,
    )


def dashboard_labor_mix(
    db: Session,
    fiscal_year: int,
    month_sequence: int | None = None,
    user: AuthenticatedUser | None = None,
) -> dict[str, list[dict[str, object]]]:
    product_scope = _product_scope_ids(db, user)
    forecast_hire_types = _aggregate_labor_dimension(db, ForecastEntry, fiscal_year, product_scope, month_sequence, TeamMember.employment_type)
    actual_hire_types = _aggregate_labor_dimension(db, ActualEntry, fiscal_year, product_scope, month_sequence, TeamMember.employment_type)
    forecast_roles = _aggregate_labor_dimension(db, ForecastEntry, fiscal_year, product_scope, month_sequence, TeamMember.role)
    actual_roles = _aggregate_labor_dimension(db, ActualEntry, fiscal_year, product_scope, month_sequence, TeamMember.role)

    labor_mix = {
        "hire_types": _combined_labor_dimension_rows("employment_type", forecast_hire_types, actual_hire_types),
        "roles": _combined_labor_dimension_rows("role", forecast_roles, actual_roles)[:5],
    }
    return _redact_dashboard_labor_mix_hours(labor_mix, user)


def _can_view_dashboard_hours(user: AuthenticatedUser | None) -> bool:
    return True if user is None else role_capabilities(user.role).get("can_view_hours", False)


def _can_view_labor_details(user: AuthenticatedUser | None) -> bool:
    return True if user is None else role_capabilities(user.role).get("can_view_labor_details", False)


def _redact_dashboard_summary_labor_details(summary: dict[str, object], user: AuthenticatedUser | None) -> dict[str, object]:
    if not _can_view_labor_details(user):
        summary["team_member_count"] = None
    return summary


def _redact_dashboard_product_labor_details(rows: list[dict[str, object]], user: AuthenticatedUser | None) -> list[dict[str, object]]:
    if not _can_view_labor_details(user):
        for row in rows:
            row["team_members"] = None
    return rows


def _redact_dashboard_summary_hours(summary: dict[str, object], user: AuthenticatedUser | None) -> dict[str, object]:
    if _can_view_dashboard_hours(user):
        return summary
    for key in ("forecasted_hours", "fytd_hours", "remaining_hours", "variance_hours"):
        summary[key] = None
    return summary


def _redact_dashboard_product_hours(rows: list[dict[str, object]], user: AuthenticatedUser | None) -> list[dict[str, object]]:
    if _can_view_dashboard_hours(user):
        return rows
    for row in rows:
        for key in ("forecasted_hours", "fytd_hours", "remaining_hours", "variance_hours", "forecast_consumed_percent"):
            row[key] = None
        bucket_totals = row.get("bucket_totals")
        if isinstance(bucket_totals, list):
            _redact_dashboard_work_type_hours(bucket_totals, user)
    return rows


def _redact_dashboard_work_type_hours(rows: list[dict[str, object]], user: AuthenticatedUser | None) -> list[dict[str, object]]:
    if _can_view_dashboard_hours(user):
        return rows
    for row in rows:
        row["forecast_hours"] = None
        row["actual_hours"] = None
    return rows


def _redact_dashboard_labor_mix_hours(labor_mix: dict[str, list[dict[str, object]]], user: AuthenticatedUser | None) -> dict[str, list[dict[str, object]]]:
    if _can_view_dashboard_hours(user):
        return labor_mix
    for rows in labor_mix.values():
        for row in rows:
            row["forecast_hours"] = None
            row["actual_hours"] = None
    return labor_mix


def product_summary(
    db: Session,
    product_id: int,
    fiscal_year: int,
    *,
    user: AuthenticatedUser | None = None,
) -> dict[str, object]:
    product = db.get(Product, product_id)
    if product is None:
        raise ValueError("Product not found")
    forecasts = _forecast_entries(db, fiscal_year, product_id)
    actuals = _actual_entries(db, fiscal_year, product_id)
    metrics = _metric_totals(forecasts, actuals)
    budget = product_budget_amount(db, product_id, fiscal_year)
    summary = {
        "product": serialize_product(product, budget),
        "fiscal_year": fiscal_year,
        **_budget_metrics(budget, metrics["forecasted_cost"]),
        **metrics,
    }
    if not _can_view_dashboard_hours(user):
        for key in ("forecasted_hours", "fytd_hours", "remaining_hours", "variance_hours"):
            summary[key] = None
    return summary


def bucket_distribution(db: Session, product_id: int, fiscal_year: int) -> list[dict[str, object]]:
    actuals = _actual_entries(db, fiscal_year, product_id)
    by_bucket: dict[int, Decimal] = defaultdict(lambda: Decimal("0"))
    buckets_by_id: dict[int, Bucket] = {}
    for entry in actuals:
        by_bucket[entry.bucket_id] += entry.hours
        buckets_by_id[entry.bucket_id] = entry.bucket

    buckets = db.scalars(select(Bucket).order_by(Bucket.id)).all()
    rows = []
    for bucket in buckets:
        hours = by_bucket.get(bucket.id, Decimal("0"))
        rows.append({"bucket_id": bucket.id, "bucket": bucket.name, "code": bucket.code, "hours": round_hours(hours)})
    return rows


def product_bucket_tables(db: Session, product_id: int, fiscal_year: int, *, can_view_rates: bool = True) -> dict[str, object]:
    product = db.get(Product, product_id)
    if product is None:
        raise ValueError("Product not found")
    months = ensure_fiscal_months(db, fiscal_year)
    buckets = db.scalars(select(Bucket).order_by(Bucket.id)).all()
    forecasts = _forecast_entries(db, fiscal_year, product_id)
    actuals = _actual_entries(db, fiscal_year, product_id)

    forecast_by_key: dict[tuple[int, int, int], Decimal] = defaultdict(lambda: Decimal("0"))
    actual_by_key: dict[tuple[int, int, int], Decimal] = defaultdict(lambda: Decimal("0"))
    member_ids_by_bucket: dict[int, set[int]] = defaultdict(set)

    for entry in forecasts:
        key = (entry.bucket_id, entry.team_member_id, entry.fiscal_month_id)
        forecast_by_key[key] += entry.hours
        member_ids_by_bucket[entry.bucket_id].add(entry.team_member_id)
    for entry in actuals:
        key = (entry.bucket_id, entry.team_member_id, entry.fiscal_month_id)
        actual_by_key[key] += entry.hours
        member_ids_by_bucket[entry.bucket_id].add(entry.team_member_id)
    members_by_id = {member.id: member for member in db.scalars(select(TeamMember).order_by(TeamMember.name)).all()}
    bucket_payloads = []

    for bucket in buckets:
        rows = []
        bucket_totals = _empty_totals()
        for member_id in sorted(member_ids_by_bucket[bucket.id], key=lambda value: members_by_id[value].name):
            member = members_by_id[member_id]
            month_cells = []
            row_totals = _empty_totals()
            for month in months:
                forecast_hours = forecast_by_key[(bucket.id, member_id, month.id)]
                actual_hours = actual_by_key[(bucket.id, member_id, month.id)]
                cell = _cell_metrics(forecast_hours, actual_hours, member.bill_rate)
                month_cells.append({"fiscal_month_id": month.id, "sequence": month.sequence, "label": month.label, **cell})
                _add_totals(row_totals, cell)
                _add_totals(bucket_totals, cell)
            rows.append(
                {
                    "team_member_id": member.id,
                    "team_member": member.name,
                    "team_member_slug": team_member_url_slug(member),
                    "bill_rate": round_hours(member.bill_rate) if can_view_rates else None,
                    "months": month_cells,
                    "totals": _rounded_totals(row_totals),
                }
            )
        bucket_payloads.append(
            {
                "bucket_id": bucket.id,
                "code": bucket.code,
                "name": bucket.name,
                "rows": rows,
                "totals": _rounded_totals(bucket_totals),
            }
        )

    return {
        "product": serialize_product(product, product_budget_amount(db, product_id, fiscal_year)),
        "fiscal_year": fiscal_year,
        "months": [serialize_month(month) for month in months],
        "buckets": bucket_payloads,
    }


def team_member_products(db: Session, team_member_id: int, fiscal_year: int, user: AuthenticatedUser | None = None) -> dict[str, object]:
    member = db.get(TeamMember, team_member_id)
    if member is None:
        raise ValueError("Team member not found")
    months = ensure_fiscal_months(db, fiscal_year)
    forecasts = [entry for entry in _forecast_entries(db, fiscal_year) if entry.team_member_id == team_member_id]
    actuals = [entry for entry in _actual_entries(db, fiscal_year) if entry.team_member_id == team_member_id]
    grouped: dict[tuple[int, int], dict[str, object]] = {}

    for entry in forecasts:
        key = (entry.product_id, entry.bucket_id)
        grouped.setdefault(
            key,
            {"product": entry.product, "bucket": entry.bucket, "forecast_hours": Decimal("0"), "actual_hours": Decimal("0")},
        )
        grouped[key]["forecast_hours"] += entry.hours
    for entry in actuals:
        key = (entry.product_id, entry.bucket_id)
        grouped.setdefault(
            key,
            {"product": entry.product, "bucket": entry.bucket, "forecast_hours": Decimal("0"), "actual_hours": Decimal("0")},
        )
        grouped[key]["actual_hours"] += entry.hours
    rows = []
    budgets = product_budget_map(db, fiscal_year)
    product_ids: set[int] = set()
    for values in grouped.values():
        product = values["product"]
        bucket = values["bucket"]
        if not _can_view_product(user, product):
            continue
        product_ids.add(product.id)
        forecast_hours = values["forecast_hours"]
        actual_hours = values["actual_hours"]
        forecast_cost = calculate_cost(forecast_hours, member.bill_rate)
        actual_cost = calculate_cost(actual_hours, member.bill_rate)
        rows.append(
            {
                "product_id": product.id,
                "product": product.name,
                "product_slug": product_url_slug(product),
                "program_area": product.office,
                "bucket_id": bucket.id,
                "bucket": bucket.name,
                "forecast_hours": round_hours(forecast_hours),
                "actual_hours": round_hours(actual_hours),
                "forecast_cost": forecast_cost,
                "actual_cost": actual_cost,
                "remaining_cost": round(forecast_cost - actual_cost, 2),
            }
        )
    projected_spend = sum(float(row["forecast_cost"]) for row in rows)
    return {
        "team_member": serialize_team_member(member, can_view_rates=_can_view_rates(user)),
        "fiscal_year": fiscal_year,
        "months": [serialize_month(month) for month in months],
        **_budget_metrics(sum((budgets.get(product_id, Decimal("0")) for product_id in product_ids), Decimal("0")), projected_spend),
        "products": rows,
    }


def _cell_metrics(forecast_hours: Decimal, actual_hours: Decimal, bill_rate: Decimal) -> dict[str, float]:
    forecast_cost = calculate_cost(forecast_hours, bill_rate)
    actual_cost = calculate_cost(actual_hours, bill_rate)
    return {
        "forecast_hours": round_hours(forecast_hours),
        "actual_hours": round_hours(actual_hours),
        "forecast_cost": forecast_cost,
        "actual_cost": actual_cost,
        "remaining_hours": round_hours(forecast_hours - actual_hours),
        "variance_hours": round_hours(actual_hours - forecast_hours),
        "remaining_cost": round(forecast_cost - actual_cost, 2),
        "variance_cost": round(actual_cost - forecast_cost, 2),
    }


def _empty_totals() -> dict[str, float]:
    return {
        "forecast_hours": 0,
        "actual_hours": 0,
        "forecast_cost": 0,
        "actual_cost": 0,
        "remaining_hours": 0,
        "variance_hours": 0,
        "remaining_cost": 0,
        "variance_cost": 0,
    }


def _add_totals(target: dict[str, float], values: dict[str, float]) -> None:
    for key in target:
        target[key] += values[key]


def _rounded_totals(values: dict[str, float]) -> dict[str, float]:
    return {key: round(value, 2) for key, value in values.items()}


def _labor_mix_rows(source: dict[str, dict[str, object]], key_name: str) -> list[dict[str, object]]:
    rows = []
    for label, values in source.items():
        row = {
            key_name: label,
            "forecast_hours": round_hours(values["forecast_hours"]),
            "actual_hours": round_hours(values["actual_hours"]),
            "forecast_cost": round(float(values["forecast_cost"]), 2),
            "actual_cost": round(float(values["actual_cost"]), 2),
            "forecast_resource_count": len(values["forecast_member_ids"]),
            "actual_resource_count": len(values["actual_member_ids"]),
        }
        if row["forecast_hours"] or row["actual_hours"] or row["forecast_resource_count"] or row["actual_resource_count"]:
            rows.append(row)
    return sorted(rows, key=lambda row: (row["forecast_resource_count"], row["forecast_hours"], row["actual_hours"]), reverse=True)


def _product_scope_ids(db: Session, user: AuthenticatedUser | None) -> set[int] | None:
    if user is None:
        return None
    program_areas = scoped_program_areas(user)
    if program_areas is None:
        return None
    if not program_areas:
        return set()
    return set(db.scalars(select(Product.id).where(Product.office.in_(program_areas))).all())


def _dashboard_team_member_count(db: Session, fiscal_year: int, user: AuthenticatedUser | None) -> int:
    product_scope = _product_scope_ids(db, user)
    if product_scope is None:
        return db.scalar(select(func.count()).select_from(TeamMember).where(TeamMember.status == "active")) or 0
    if not product_scope:
        return 0
    forecast_members = (
        select(ForecastEntry.team_member_id.label("team_member_id"))
        .join(ForecastEntry.fiscal_month)
        .where(FiscalMonth.fiscal_year == fiscal_year, ForecastEntry.product_id.in_(product_scope))
    )
    actual_members = (
        select(ActualEntry.team_member_id.label("team_member_id"))
        .join(ActualEntry.fiscal_month)
        .where(FiscalMonth.fiscal_year == fiscal_year, ActualEntry.product_id.in_(product_scope))
    )
    assigned_members = select(ProductTeamMember.team_member_id.label("team_member_id")).where(
        ProductTeamMember.product_id.in_(product_scope)
    )
    unique_members = union(forecast_members, actual_members, assigned_members).subquery()
    return int(db.scalar(select(func.count()).select_from(unique_members)) or 0)


def _can_view_product(user: AuthenticatedUser | None, product: Product) -> bool:
    return True if user is None else can_view_product_office(user, product.office)


def _can_view_rates(user: AuthenticatedUser | None) -> bool:
    return True if user is None else role_capabilities(user.role).get("can_view_rates", False)


def _bucket_total_rows(
    buckets: list[Bucket],
    forecasts: list[ForecastEntry],
    actuals: list[ActualEntry],
) -> list[dict[str, object]]:
    by_bucket: dict[int, dict[str, Decimal | float]] = defaultdict(
        lambda: {"forecast_hours": Decimal("0"), "actual_hours": Decimal("0"), "forecast_cost": 0.0, "actual_cost": 0.0}
    )

    for entry in forecasts:
        by_bucket[entry.bucket_id]["forecast_hours"] += entry.hours
        by_bucket[entry.bucket_id]["forecast_cost"] += calculate_cost(entry.hours, entry.team_member.bill_rate)
    for entry in actuals:
        by_bucket[entry.bucket_id]["actual_hours"] += entry.hours
        by_bucket[entry.bucket_id]["actual_cost"] += calculate_cost(entry.hours, entry.team_member.bill_rate)

    return [
        {
            "bucket_id": bucket.id,
            "bucket": bucket.name,
            "bucket_code": bucket.code,
            "forecast_hours": round_hours(by_bucket[bucket.id]["forecast_hours"]),
            "actual_hours": round_hours(by_bucket[bucket.id]["actual_hours"]),
            "forecast_cost": round(float(by_bucket[bucket.id]["forecast_cost"]), 2),
            "actual_cost": round(float(by_bucket[bucket.id]["actual_cost"]), 2),
        }
        for bucket in buckets
    ]
