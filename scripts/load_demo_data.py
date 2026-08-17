"""Populate ONE tenant with realistic demo data — a dev/demo convenience, NOT
part of the product flow (no global seeding). Idempotent: clears the tenant's
existing demo rows first.

Usage:  python -m scripts.load_demo_data admin@cloudray.ai
"""
import sys
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.db import SessionLocal
from app import models as m


def main(email: str) -> None:
    s = SessionLocal()
    u = s.query(m.User).filter(m.User.email == email).first()
    if not u:
        print(f"No user with email {email!r}. Sign up first."); return
    tid = u.tenant_id
    ws = u.workspace or "demo"

    # wipe this tenant's existing data (keep users)
    inv_ids = [i.id for i in s.query(m.Invoice).filter(m.Invoice.tenant_id == tid).all()]
    if inv_ids:
        s.query(m.LineItem).filter(m.LineItem.invoice_id.in_(inv_ids)).delete(synchronize_session=False)
        s.query(m.Recommendation).filter(m.Recommendation.invoice_id.in_(inv_ids)).delete(synchronize_session=False)
        s.query(m.Finding).filter(m.Finding.invoice_id.in_(inv_ids)).delete(synchronize_session=False)
    for Model in (m.Invoice, m.Anomaly, m.Pool, m.Schedule, m.Constraint, m.CloudConnection):
        s.query(Model).filter(Model.tenant_id == tid).delete(synchronize_session=False)
    s.commit()

    p_start = datetime(2026, 5, 1)
    p_end = datetime(2026, 5, 31)

    services = [
        ("AmazonEC2", "us-east-1", 48200), ("AmazonRDS", "us-east-1", 21450),
        ("AmazonS3", "us-east-1", 12880), ("AWSLambda", "us-east-1", 7340),
        ("AmazonCloudFront", "global", 6120), ("AmazonElastiCache", "us-east-1", 5210),
        ("AmazonBedrock", "us-east-1", 9870), ("AmazonEKS", "us-east-1", 4180),
    ]
    total = sum(c for _, _, c in services)
    inv = m.Invoice(tenant_id=tid, filename="aws-statement-may-2026.pdf", source_format="pdf",
                    cloud="aws", workspace=ws, account_id="284711940826", currency="USD",
                    period_start=p_start, period_end=p_end, total_cost=total, line_count=len(services))
    s.add(inv); s.flush()
    for svc, region, cost in services:
        s.add(m.LineItem(invoice_id=inv.id, service=svc, region=region,
                         line_item_type="OnDemand", cost=cost, usage_amount=cost / 0.12,
                         usage_unit="USD", usage_date=p_end))

    recs = [
        ("AmazonEC2", "rightsize", "Right-size 14 over-provisioned EC2 instances",
         48200, 33700, 14500, "high", "low"),
        ("AmazonRDS", "commitment", "Purchase 1-yr RDS Reserved Instances (no upfront)",
         21450, 14600, 6850, "high", "low"),
        ("AmazonS3", "architecture", "Apply S3 Intelligent-Tiering + lifecycle expiry",
         12880, 9900, 2980, "medium", "low"),
        ("AmazonBedrock", "alternative", "Route summarization traffic to a cheaper model",
         9870, 6400, 3470, "medium", "medium"),
        ("AmazonElastiCache", "rightsize", "Downsize 3 idle ElastiCache nodes",
         5210, 3100, 2110, "high", "low"),
    ]
    for svc, kind, title, cur, proj, save, conf, eff in recs:
        s.add(m.Recommendation(invoice_id=inv.id, service=svc, kind=kind, title=title,
              description=title, current_monthly=cur, projected_monthly=proj,
              est_monthly_savings=save, confidence=conf, effort=eff, status="new"))

    anomalies = [
        ("AmazonEC2", "us-east-1", 1200, 4300, "high"),
        ("AmazonBedrock", "us-east-1", 5200, 9870, "high"),
        ("AmazonCloudFront", "global", 4100, 6120, "medium"),
    ]
    for svc, region, base, cur, sev in anomalies:
        s.add(m.Anomaly(tenant_id=tid, cloud="aws", service=svc, region=region,
              baseline_usd=base, current_usd=cur, delta_usd=cur - base,
              delta_pct=(cur - base) / base * 100, baseline_window="7d_avg",
              severity=sev, status="new"))

    pools = [
        ("Engineering", "business_unit", 90000, 71200, 86500),
        ("Data Platform", "team", 45000, 38900, 47200),
        ("ML / Bedrock", "product_line", 20000, 16100, 21300),
    ]
    for name, typ, budget, cur, fc in pools:
        s.add(m.Pool(tenant_id=tid, name=name, type=typ, monthly_budget_usd=budget,
              current_spend_usd=cur, forecast_usd=fc, owner=f"{name.split()[0].lower()}@demo.co"))

    s.add(m.Schedule(tenant_id=tid, name="Non-prod nightly stop", description="Stop dev/stage EC2 + RDS overnight",
          pattern="weekdays 20:00–07:00 ET", timezone="America/New_York", target_count=22,
          avg_hourly_rate_usd=0.34, est_monthly_savings_usd=4200, status="active"))
    s.add(m.Constraint(tenant_id=tid, name="Require CostCenter tag", type="required_tag",
          description="All resources must carry a CostCenter tag", enforcement="advisory",
          enabled=True, scope="{}", params="{}"))
    s.add(m.CloudConnection(tenant_id=tid, workspace=ws, cloud="aws",
          display_name="Production · 284711940826", account_id="284711940826",
          role_arn="arn:aws:iam::284711940826:role/cloudray-finops-read",
          sync_method="iam_role", sync_method_label="Cross-account IAM role + Cost Explorer",
          status="active", last_synced_at=datetime.utcnow(),
          next_sync_at=datetime.utcnow() + timedelta(hours=24),
          bills_ingested_30d=30, monthly_spend_usd=total))

    s.commit()
    print(f"Loaded demo data for {email} (tenant {tid}): "
          f"1 invoice ${total:,.0f}, {len(recs)} recs, {len(anomalies)} anomalies, "
          f"{len(pools)} pools, 1 schedule, 1 policy, 1 connection.")
    s.close()


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "admin@cloudray.ai")
