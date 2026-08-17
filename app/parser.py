"""
Parsers for AWS billing data.

Handles three shapes:
  1. AWS Cost & Usage Report (CUR) CSV — slash-namespaced columns like lineItem/UnblendedCost
  2. AWS Bills / Cost Explorer CSV — flat columns like Service, Cost, UsageType
  3. AWS PDF invoice — best-effort summary extraction (service-level only)

Column matching is fuzzy: lowercased, stripped of /_- and spaces.
"""
from __future__ import annotations
import csv
import io
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Iterable, Optional

# ----- column aliasing -------------------------------------------------------

def _norm(s: str) -> str:
    return re.sub(r"[\s/_\-]+", "", (s or "").lower())


AWS_COLUMN_ALIASES = {
    "service": [
        "lineitemproductcode", "productcode", "productname", "productproductname",
        "service", "servicename", "service_code",
    ],
    "usage_type": ["lineitemusagetype", "usagetype", "usage_type"],
    "operation":  ["lineitemoperation", "operation"],
    "resource_id":["lineitemresourceid", "resourceid", "resource_id", "arn"],
    "instance_type":["productinstancetype", "instancetype", "ec2instancetype", "dbinstanceclass"],
    "region":     ["productregion", "region", "lineitemregion"],
    "line_item_type":["lineitemlineitemtype", "lineitemtype", "chargetype"],
    "usage_amount":["lineitemusageamount", "usageamount", "usagequantity", "quantity"],
    "usage_unit": ["pricingunit", "lineitemusagedescriptionunit", "unit", "usageunit"],
    "cost": [
        "lineitemunblendedcost", "lineitemnetunblendedcost", "lineitemblendedcost",
        "unblendedcost", "blendedcost", "amortizedcost", "netamortizedcost",
        "cost", "amount", "totalcost", "charge", "totalamount",
    ],
    "usage_date": [
        "lineitemusagestartdate", "usagestartdate", "startdate",
        "billbillingperiodstartdate", "billingperiodstart", "date", "period",
    ],
    "currency":   ["lineitemcurrencycode", "currency", "currencycode"],
    "account_id": ["lineitemusageaccountid", "linkedaccountid", "accountid"],
}

AZURE_COLUMN_ALIASES = {
    # Azure Cost Management exports / EA usage detail / MCA usage detail
    "service": [
        "metercategory", "servicename", "consumedservice", "metersubcategory",
    ],
    "usage_type": ["metersubcategory", "metername"],
    "operation":  ["metername"],
    "resource_id":["resourceid", "instanceid"],
    "instance_type":["productname", "metername"],  # Azure has no clean instance type column; meter is usually "Standard_D2s v3" or similar
    "region":     ["resourcelocation", "meterregion", "location"],
    "line_item_type":["chargetype", "pricingmodel"],
    "usage_amount":["quantity", "consumedquantity"],
    "usage_unit": ["unitofmeasure"],
    "cost": [
        "costinbillingcurrency", "cost", "pretaxcost", "costinusd", "billingcost",
        "extendedcost", "chargesbilledseparately",
    ],
    "usage_date": [
        "date", "usagedatetime", "billingperiodstartdate", "usagestartdate",
        "billingperiodstart", "billingstartdate",
    ],
    "currency":   ["billingcurrencycode", "billingcurrency", "currency"],
    "account_id": ["subscriptionid", "subscriptionguid", "billingaccountid"],
}

GCP_COLUMN_ALIASES = {
    # GCP Cloud Billing report CSV
    "service":    ["servicedescription", "service"],
    "usage_type": ["skudescription", "sku"],
    "operation":  ["skudescription"],
    "resource_id":["resourcename", "resource"],
    "instance_type":["skudescription"],  # GCP encodes machine type in SKU description
    "region":     ["location", "region", "zone"],
    "line_item_type":["costtype", "creditstype"],
    "usage_amount":["usageamount", "usageamountinpricingunits"],
    "usage_unit": ["usageunit", "usagepricingunit"],
    "cost": [
        "cost", "cost", "subtotal", "subtotalbeforecredits", "totalcost",
    ],
    "usage_date": [
        "usagestartdate", "usageenddate", "invoicemonth", "date",
    ],
    "currency":   ["currency"],
    "account_id": ["projectid", "projectname", "billingaccountid"],
}

ALIAS_BY_CLOUD = {
    "aws": AWS_COLUMN_ALIASES,
    "azure": AZURE_COLUMN_ALIASES,
    "gcp": GCP_COLUMN_ALIASES,
}


def detect_cloud(fieldnames: list[str]) -> str:
    """Sniff which cloud emitted this CSV based on its column shape."""
    norm = {_norm(f) for f in fieldnames}
    azure_signals = {
        "metercategory", "metersubcategory", "costinbillingcurrency",
        "consumedservice", "subscriptionid", "subscriptionguid",
        "resourcegroup", "resourcegroupname", "billingaccountid",
        "billingcurrencycode", "metername", "meterregion",
    }
    gcp_signals = {
        "servicedescription", "skudescription", "projectid", "projectname",
        "creditstype", "creditamount", "invoicemonth", "billingaccountid",
        "subtotalbeforecredits",
    }
    aws_signals = {
        "lineitemproductcode", "lineitemunblendedcost", "lineitemusagestartdate",
        "productproductname", "lineitemresourceid", "lineitemusageaccountid",
        "savingsplanssavingsplanarn", "unblendedcost", "blendedcost",
    }
    az = len(norm & azure_signals)
    gc = len(norm & gcp_signals)
    aw = len(norm & aws_signals)
    if az >= 2 and az >= gc and az >= aw:
        return "azure"
    if gc >= 2 and gc >= aw:
        return "gcp"
    if aw >= 1:
        return "aws"
    # heuristic fallback: GCP exports often have "Cost ($)" header — already
    # counted above. If nothing matches, return "aws" (legacy default).
    return "aws"


def map_columns(fieldnames: list[str], cloud: str = "aws") -> dict[str, Optional[str]]:
    """Return {logical_name: actual_csv_column or None} for the given cloud."""
    norm_to_actual = { _norm(f): f for f in fieldnames }
    result: dict[str, Optional[str]] = {}
    for logical, candidates in ALIAS_BY_CLOUD[cloud].items():
        match = next((norm_to_actual[c] for c in candidates if c in norm_to_actual), None)
        result[logical] = match
    return result


# ----- date parsing ----------------------------------------------------------

DATE_FORMATS = [
    "%Y-%m-%dT%H:%M:%S.%fZ",
    "%Y-%m-%dT%H:%M:%SZ",
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%d",
    "%m/%d/%Y",
    "%d/%m/%Y",
    "%b %Y",
]


def parse_date(s: Optional[str]) -> Optional[datetime]:
    if not s:
        return None
    s = s.strip()
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            continue
    # fall back: try to pull YYYY-MM
    m = re.search(r"(\d{4})-(\d{1,2})(?:-(\d{1,2}))?", s)
    if m:
        try:
            return datetime(int(m.group(1)), int(m.group(2)), int(m.group(3) or 1))
        except ValueError:
            pass
    return None


def to_float(s) -> float:
    if s is None or s == "":
        return 0.0
    try:
        return float(str(s).replace(",", "").replace("$", "").strip())
    except ValueError:
        return 0.0


# ----- service code normalisation -------------------------------------------

SERVICE_CANONICAL = {
    # wide billing-summary column names (e.g. "EC2-Instances($)")
    "ec2instances":              "Amazon EC2",
    "ec2other":                  "Amazon EC2",
    "ec2elasticgpus":            "Amazon EC2",
    "relationaldatabaseservice": "Amazon RDS",
    "simplestorageconfiguration": "Amazon S3",
    "elasticcomputecloud":       "Amazon EC2",
    "elementalmedialive":        "AWS Elemental MediaLive",
    "elementalmediaconvert":     "AWS Elemental MediaConvert",
    "elementalmediaconnect":     "AWS Elemental MediaConnect",
    "elementalmediapackage":     "AWS Elemental MediaPackage",
    "datatransfer":              "AWS Data Transfer",
    "ec2containerregistryecr":   "Amazon ECR",
    "ec2containerregistry":      "Amazon ECR",
    "costexplorer":              "AWS Cost Explorer",
    "keymanagementservice":      "AWS KMS",
    "systemsmanager":            "AWS Systems Manager",
    "secretsmanager":            "AWS Secrets Manager",
    # short codes
    "amazonec2": "Amazon EC2",
    "ec2": "Amazon EC2",
    "amazonrds": "Amazon RDS",
    "rds": "Amazon RDS",
    "amazons3": "Amazon S3",
    "s3": "Amazon S3",
    "amazoncloudwatch": "Amazon CloudWatch",
    "cloudwatch": "Amazon CloudWatch",
    "amazonvpc": "Amazon VPC",
    "amazonnatgateway": "Amazon VPC",
    "awsnatgateway": "Amazon VPC",
    "awsdatatransfer": "AWS Data Transfer",
    "datatransfer": "AWS Data Transfer",
    "amazonelasticache": "Amazon ElastiCache",
    "elasticache": "Amazon ElastiCache",
    "amazonelb": "Elastic Load Balancing",
    "amazonloadbalancing": "Elastic Load Balancing",
    "awselb": "Elastic Load Balancing",
    "awslambda": "AWS Lambda",
    "lambda": "AWS Lambda",
    "amazondynamodb": "Amazon DynamoDB",
    "dynamodb": "Amazon DynamoDB",
    "amazonecs": "Amazon ECS",
    "amazoneks": "Amazon EKS",
    "amazonopensearchservice": "Amazon OpenSearch",
    "amazonelasticsearch": "Amazon OpenSearch",
    "amazonsagemaker": "Amazon SageMaker",
    "amazonkinesis": "Amazon Kinesis",
    "amazonsqs": "Amazon SQS",
    "amazonsns": "Amazon SNS",
    "amazonroute53": "Amazon Route 53",
    "amazoncloudfront": "Amazon CloudFront",
    "awssecretsmanager": "AWS Secrets Manager",
    "awskms": "AWS KMS",
    "awsglue": "AWS Glue",
    "amazonathena": "Amazon Athena",
    "amazonredshift": "Amazon Redshift",
    "amazonefs": "Amazon EFS",
    "amazonebs": "Amazon EBS",
    "awsbackup": "AWS Backup",
    "awsconfig": "AWS Config",
    "awscloudtrail": "AWS CloudTrail",
    "awsguardduty": "Amazon GuardDuty",
    "amazonwaf": "AWS WAF",
    "awswaf": "AWS WAF",
    # AWS Statement PDF long names
    "amazonelasticcomputecloud":            "Amazon EC2",
    "amazonrelationaldatabaseservice":      "Amazon RDS",
    "amazonsimplestorageservice":           "Amazon S3",
    "amazonsimplequeueservice":             "Amazon SQS",
    "amazonsimplenotificationservice":      "Amazon SNS",
    "amazonsimpleemailservice":             "Amazon SES",
    "amazonelasticcontainerserviceforkubernetes": "Amazon EKS",
    "amazonelasticcontainerservice":        "Amazon ECS",
    "amazonec2containerregistryecr":        "Amazon ECR",
    "amazonec2containerregistry":           "Amazon ECR",
    "amazonecr":                            "Amazon ECR",
    "awselementalmedialive":                "AWS Elemental MediaLive",
    "awselementalmediaconnect":             "AWS Elemental MediaConnect",
    "awselementalmediaconvert":             "AWS Elemental MediaConvert",
    "awselementalmediapackage":             "AWS Elemental MediaPackage",
    "awsxray":                              "AWS X-Ray",
    "amazonapigateway":                     "Amazon API Gateway",
    "awscertificatemanager":                "AWS Certificate Manager",
    "awsstepfunctions":                     "AWS Step Functions",
    "awsfargate":                           "AWS Fargate",
    "amazonelasticfilesystem":              "Amazon EFS",
    "amazonelasticblockstore":              "Amazon EBS",
    "amazonmq":                             "Amazon MQ",
    "amazonkinesisfirehose":                "Amazon Kinesis Firehose",
    "amazonkinesisdatastreams":             "Amazon Kinesis Data Streams",
    "amazoncognito":                        "Amazon Cognito",
    "amazonpolly":                          "Amazon Polly",
    "amazonrekognition":                    "Amazon Rekognition",
    "amazontranscribe":                     "Amazon Transcribe",
    "amazontranslate":                      "Amazon Translate",
    "amazoncomprehend":                     "Amazon Comprehend",
    "amazonbedrock":                        "Amazon Bedrock",
    "amazonopensearchserverless":           "Amazon OpenSearch Serverless",
    "amazonvirtualprivatecloud":            "Amazon VPC",
    "elasticloadbalancing":                 "Elastic Load Balancing",
    "amazonelasticloadbalancing":           "Elastic Load Balancing",
    "awscloudshell":                        "AWS CloudShell",
    "amazonglacier":                        "Amazon S3 Glacier",
    "amazonsagemakerai":                    "Amazon SageMaker",
}


def canonical_service(raw: str) -> str:
    if not raw:
        return "Unknown"
    n = _norm(raw)
    if n in SERVICE_CANONICAL:
        return SERVICE_CANONICAL[n]
    return raw.strip()


# ----- Azure service canonicalization ---------------------------------------

AZURE_SERVICE_CANONICAL = {
    "virtualmachines":           "Azure Virtual Machines",
    "virtualmachineslicenses":   "Azure Virtual Machines",
    "microsoftcompute":          "Azure Virtual Machines",
    "compute":                   "Azure Virtual Machines",
    "storage":                   "Azure Storage",
    "microsoftstorage":          "Azure Storage",
    "blobstorage":               "Azure Storage",
    "tablestorage":              "Azure Storage",
    "queuestorage":              "Azure Storage",
    "filesstorage":              "Azure Storage",
    "sqldatabase":               "Azure SQL Database",
    "microsoftsql":              "Azure SQL Database",
    "sqlmanagedinstance":        "Azure SQL Managed Instance",
    "azuredatabaseforpostgresql":"Azure Database for PostgreSQL",
    "azuredatabaseformysql":     "Azure Database for MySQL",
    "cosmosdb":                  "Azure Cosmos DB",
    "azurecosmosdb":             "Azure Cosmos DB",
    "appservice":                "Azure App Service",
    "applicationgateway":        "Azure Application Gateway",
    "loadbalancer":              "Azure Load Balancer",
    "vpngateway":                "Azure VPN Gateway",
    "virtualnetwork":            "Azure Virtual Network",
    "expressroute":              "Azure ExpressRoute",
    "bandwidth":                 "Azure Bandwidth",
    "publicipaddresses":         "Azure Public IP",
    "publicipaddress":           "Azure Public IP",
    "azureddosprotection":       "Azure DDoS Protection",
    "azurefirewall":             "Azure Firewall",
    "azurefrontdoor":            "Azure Front Door",
    "containerregistry":         "Azure Container Registry",
    "containerinstances":        "Azure Container Instances",
    "kubernetesservice":         "Azure Kubernetes Service",
    "azurekubernetesservice":    "Azure Kubernetes Service",
    "microsoftcontainerservice": "Azure Kubernetes Service",
    "functions":                 "Azure Functions",
    "logicapps":                 "Azure Logic Apps",
    "loganalytics":              "Azure Log Analytics",
    "loganalyticsworkspace":     "Azure Log Analytics",
    "applicationinsights":       "Azure Application Insights",
    "monitor":                   "Azure Monitor",
    "azuremonitor":              "Azure Monitor",
    "keyvault":                  "Azure Key Vault",
    "apimanagement":             "Azure API Management",
    "synapseanalytics":          "Azure Synapse Analytics",
    "datafactory":               "Azure Data Factory",
    "databricks":                "Azure Databricks",
    "azureopenai":               "Azure OpenAI",
    "cognitiveservices":         "Azure AI Services",
    "azureaiservices":           "Azure AI Services",
    "machinelearning":           "Azure Machine Learning",
    "cacheforredis":             "Azure Cache for Redis",
    "azurecacheforredis":        "Azure Cache for Redis",
    "servicebus":                "Azure Service Bus",
    "eventhubs":                 "Azure Event Hubs",
    "eventgrid":                 "Azure Event Grid",
    "notificationhubs":          "Azure Notification Hubs",
    "dnszones":                  "Azure DNS",
    "azuredns":                  "Azure DNS",
    "trafficmanager":            "Azure Traffic Manager",
    "cdn":                       "Azure CDN",
    "azurecdn":                  "Azure CDN",
    "natgateway":                "Azure NAT Gateway",
    "azurenatgateway":           "Azure NAT Gateway",
    "managedidentities":         "Azure Managed Identities",
    "azurebackup":               "Azure Backup",
    "siterecovery":              "Azure Site Recovery",
    "purview":                   "Azure Purview",
}


def azure_canonical_service(raw: str) -> str:
    if not raw:
        return "Unknown"
    n = _norm(raw)
    if n in AZURE_SERVICE_CANONICAL:
        return AZURE_SERVICE_CANONICAL[n]
    # Strip "Microsoft." prefix from ConsumedService
    if raw.startswith("Microsoft."):
        suffix = raw[len("Microsoft."):]
        n2 = _norm(suffix)
        if n2 in AZURE_SERVICE_CANONICAL:
            return AZURE_SERVICE_CANONICAL[n2]
        return f"Azure {suffix}"
    return raw.strip()


# ----- GCP service canonicalization ----------------------------------------

GCP_SERVICE_CANONICAL = {
    "computeengine":            "Compute Engine",
    "cloudstorage":             "Cloud Storage",
    "cloudsql":                 "Cloud SQL",
    "cloudspanner":             "Cloud Spanner",
    "cloudbigtable":            "Cloud Bigtable",
    "firestore":                "Firestore",
    "bigquery":                 "BigQuery",
    "bigqueryreservation":      "BigQuery Reservations",
    "kubernetesengine":         "Google Kubernetes Engine",
    "googlekubernetesengine":   "Google Kubernetes Engine",
    "cloudfunctions":           "Cloud Functions",
    "cloudrun":                 "Cloud Run",
    "appengine":                "App Engine",
    "pubsub":                   "Pub/Sub",
    "pubsublite":               "Pub/Sub Lite",
    "memorystoreforredis":      "Memorystore for Redis",
    "memorystoreformemcached":  "Memorystore for Memcached",
    "cloudlogging":             "Cloud Logging",
    "stackdriverlogging":       "Cloud Logging",
    "cloudmonitoring":          "Cloud Monitoring",
    "stackdrivermonitoring":    "Cloud Monitoring",
    "cloudtrace":               "Cloud Trace",
    "clouddns":                 "Cloud DNS",
    "cloudkms":                 "Cloud KMS",
    "cloudbuild":               "Cloud Build",
    "containerregistry":        "Container Registry",
    "artifactregistry":         "Artifact Registry",
    "vertexai":                 "Vertex AI",
    "dataflow":                 "Dataflow",
    "dataproc":                 "Dataproc",
    "datafusion":               "Data Fusion",
    "datastream":               "Datastream",
    "looker":                   "Looker",
    "lookerstudio":             "Looker Studio",
    "networking":               "GCP Networking",
    "networkservice":           "GCP Networking",
    "cloudcdn":                 "Cloud CDN",
    "cloudloadbalancing":       "Cloud Load Balancing",
    "cloudnat":                 "Cloud NAT",
    "vpcnetwork":               "VPC Network",
    "cloudvpn":                 "Cloud VPN",
    "cloudinterconnect":        "Cloud Interconnect",
    "cloudidentity":            "Cloud Identity",
    "iamcredentials":           "IAM",
    "iam":                      "IAM",
    "secretmanager":            "Secret Manager",
    "cloudtasks":               "Cloud Tasks",
    "cloudscheduler":           "Cloud Scheduler",
    "cloudendpoints":           "Cloud Endpoints",
    "apigateway":               "API Gateway",
    "filestore":                "Filestore",
    "persistentdisk":           "Persistent Disk",
    "translation":              "Cloud Translation",
    "speechtotext":             "Speech-to-Text",
    "texttospeech":             "Text-to-Speech",
    "vision":                   "Vision API",
    "documentai":               "Document AI",
    "naturallanguage":          "Natural Language",
    "supportcost":              "GCP Support",
    "support":                  "GCP Support",
}


def gcp_canonical_service(raw: str) -> str:
    if not raw:
        return "Unknown"
    n = _norm(raw)
    if n in GCP_SERVICE_CANONICAL:
        return GCP_SERVICE_CANONICAL[n]
    return raw.strip()


def canonical_for(cloud: str, raw: str) -> str:
    if cloud == "azure":
        return azure_canonical_service(raw)
    if cloud == "gcp":
        return gcp_canonical_service(raw)
    return canonical_service(raw)


# ----- result type -----------------------------------------------------------

@dataclass
class ParsedLine:
    service: str
    usage_type: str = ""
    operation: str = ""
    resource_id: str = ""
    instance_type: str = ""
    region: str = ""
    line_item_type: str = ""
    usage_amount: float = 0.0
    usage_unit: str = ""
    cost: float = 0.0
    usage_date: Optional[datetime] = None


@dataclass
class ParseResult:
    lines: list[ParsedLine]
    period_start: Optional[datetime]
    period_end: Optional[datetime]
    currency: str
    account_id: Optional[str]
    total_cost: float
    source_format: str
    cloud: str = "aws"


# ----- AWS wide billing summary (service-per-column format) -----------------
# AWS billing console exports a "summary" CSV where each service is a column:
#   Service, EC2-Instances($), Relational Database Service($), S3($), ...
#   Total,   1200.00,          450.00,                         300.00, ...

_WIDE_SKIP_SERVICES = {
    "tax", "taxes", "total", "subtotal", "totalcosts", "credits", "credit",
    "discount", "discounts", "rounding",
}

# Rows whose "Service" cell is an aggregate header, not a billing period.
_WIDE_AGGREGATE_ROW_RE = re.compile(
    r"^\s*(service\s+total|account\s+total|grand\s+total|total)\s*$",
    re.IGNORECASE,
)


def _is_aws_wide_billing(fieldnames: list[str]) -> bool:
    """Detect the AWS wide billing summary format: ≥2 columns ending in ($)."""
    return sum(1 for f in fieldnames if re.search(r"\(\$\)\s*$", f)) >= 2


def _parse_aws_wide_billing(reader, fieldnames: list[str]) -> ParseResult:
    """Parse wide billing CSV where each service is a column header.

    AWS exports two kinds of row in this format:
      • A "Service total" aggregate (sum of all periods) — SKIP to avoid double-count.
      • One row per billing period, e.g. "2026-01-01" — USE these.
    The "Total costs($)" column is also an aggregate; skip it too.
    """
    dollar_cols = [f for f in fieldnames if re.search(r"\(\$\)\s*$", f)]
    # Column that identifies what the row represents (account / period label).
    service_col = next(
        (f for f in fieldnames if _norm(f) in ("service", "accountname", "account", "linkedaccount")),
        None,
    )

    totals: dict[str, float] = {}
    period_start: Optional[datetime] = None
    period_end:   Optional[datetime] = None

    for row in reader:
        # Skip aggregate summary rows ("Service total", "Total", …)
        if service_col:
            row_label = (row.get(service_col) or "").strip()
            if _WIDE_AGGREGATE_ROW_RE.match(row_label):
                continue
            # Capture period from date-labelled rows (e.g. "2026-01-01")
            d = parse_date(row_label)
            if d:
                period_start = min(period_start, d) if period_start else d
                period_end   = max(period_end,   d) if period_end   else d

        for col in dollar_cols:
            cost = to_float(row.get(col, ""))
            if cost <= 0:
                continue
            svc_raw = re.sub(r"\s*\(\$\)\s*$", "", col).strip()
            if _norm(svc_raw) in _WIDE_SKIP_SERVICES:
                continue
            totals[svc_raw] = totals.get(svc_raw, 0.0) + cost

    lines: list[ParsedLine] = []
    total = 0.0
    for svc_raw, cost in sorted(totals.items(), key=lambda kv: -kv[1]):
        lines.append(ParsedLine(
            service=canonical_service(svc_raw),
            cost=cost,
            usage_date=period_start,
        ))
        total += cost

    if not lines:
        raise ValueError(
            "Could not find any service costs in this AWS billing summary CSV."
        )
    return ParseResult(
        lines=lines,
        period_start=period_start,
        period_end=period_end,
        currency="USD",
        account_id=None,
        total_cost=total,
        source_format="csv",
        cloud="aws",
    )


# ----- CSV -------------------------------------------------------------------

def parse_csv(content: bytes, cloud_override: Optional[str] = None) -> ParseResult:
    text = content.decode("utf-8-sig", errors="replace")
    sample = text[:4096]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t") if sample.strip() else csv.excel
    except csv.Error:
        dialect = csv.excel
    reader = csv.DictReader(io.StringIO(text), dialect=dialect)
    fieldnames = reader.fieldnames or []

    # AWS billing console "Summary" export: services are columns, not rows.
    if not cloud_override and _is_aws_wide_billing(fieldnames):
        return _parse_aws_wide_billing(reader, fieldnames)

    cloud = cloud_override or detect_cloud(fieldnames)
    cols = map_columns(fieldnames, cloud=cloud)
    if not cols.get("cost") or not cols.get("service"):
        raise ValueError(
            f"Could not find cost/service columns for cloud={cloud}. "
            f"Detected headers: {fieldnames[:10]}..."
        )

    lines: list[ParsedLine] = []
    period_start = period_end = None
    currency: Optional[str] = None
    account_id: Optional[str] = None
    total = 0.0

    for row in reader:
        cost = to_float(row.get(cols["cost"]))
        usage_amt = to_float(row.get(cols["usage_amount"])) if cols["usage_amount"] else 0.0
        if cost == 0.0 and usage_amt == 0.0:
            continue

        date = parse_date(row.get(cols["usage_date"])) if cols["usage_date"] else None
        if date:
            period_start = min(period_start, date) if period_start else date
            period_end = max(period_end, date) if period_end else date
        if cols["currency"] and not currency:
            v = (row.get(cols["currency"]) or "").strip()
            if v:
                currency = v
        if cols["account_id"] and not account_id:
            v = (row.get(cols["account_id"]) or "").strip()
            if v:
                account_id = v

        raw_service = row.get(cols["service"], "")
        # GCP often keeps both Service description and SKU description — keep
        # SKU as usage_type for finer detection.
        line = ParsedLine(
            service=canonical_for(cloud, raw_service),
            usage_type=(row.get(cols["usage_type"]) or "").strip() if cols["usage_type"] else "",
            operation=(row.get(cols["operation"]) or "").strip() if cols["operation"] else "",
            resource_id=(row.get(cols["resource_id"]) or "").strip() if cols["resource_id"] else "",
            instance_type=(row.get(cols["instance_type"]) or "").strip() if cols["instance_type"] else "",
            region=(row.get(cols["region"]) or "").strip() if cols["region"] else "",
            line_item_type=(row.get(cols["line_item_type"]) or "").strip() if cols["line_item_type"] else "",
            usage_amount=usage_amt,
            usage_unit=(row.get(cols["usage_unit"]) or "").strip() if cols["usage_unit"] else "",
            cost=cost,
            usage_date=date,
        )
        lines.append(line)
        total += cost

    return ParseResult(
        lines=lines,
        period_start=period_start,
        period_end=period_end,
        currency=currency or "USD",
        account_id=account_id,
        total_cost=total,
        source_format="csv",
        cloud=cloud,
    )


# ----- PDF (best-effort) ----------------------------------------------------

# AWS Statement PDF format examples:
#   "Amazon Elastic Compute Cloud USD 5,971.96"
#   "  Charges USD 5,060.98"
#   "  GST USD 910.98"
# We capture the gross (first line) and skip the Charges/GST sub-lines.
SERVICE_LINE_RE = re.compile(
    r"^(?P<svc>[A-Za-z][A-Za-z0-9 \-\(\)/&,]+?)\s+(?:USD|US\$|\$)\s*(?P<cost>[\d,]+\.\d{2})\s*$"
)

# Sub-line labels that always appear *under* a service header in AWS Statements.
PDF_SUBLINE_LABELS = {
    "charges", "gst", "credits", "tax", "vat", "discount", "subtotal",
    "promotional credit", "promotional credits", "rounding adjustments",
    "amazon web services rounding adjustments",
}

# Lines that are bill-level summaries, not services.
PDF_SKIP_PREFIXES = (
    "total", "amount due", "aws service charges", "summary",
    "total for this statement", "total amount due",
    "amazon web services india", "amazon web services statement",
    "amazon web services emea", "all charges and prices",
    "this account summary", "please note", "submit feedback",
    "greetings from", "additional information",
)


def parse_pdf(content: bytes, filename: str = "invoice.pdf") -> ParseResult:
    import pdfplumber
    lines: list[ParsedLine] = []
    period_start = period_end = None
    currency = "USD"
    account_id: Optional[str] = None
    total = 0.0

    with pdfplumber.open(io.BytesIO(content)) as pdf:
        text = "\n".join((p.extract_text() or "") for p in pdf.pages)

    # ----- billing period ----------------------------------------------------
    # "billing period November 1 - November 30 , 2025"
    m = re.search(
        r"billing period\s+([A-Za-z]+\s+\d{1,2})\s*[-–]\s*([A-Za-z]+\s+\d{1,2})\s*,?\s*(\d{4})",
        text, re.IGNORECASE,
    )
    if m:
        for fmt in ("%B %d %Y", "%b %d %Y"):
            try:
                period_start = datetime.strptime(f"{m.group(1)} {m.group(3)}", fmt)
                period_end = datetime.strptime(f"{m.group(2)} {m.group(3)}", fmt)
                break
            except ValueError:
                continue
    # Fallback: "Month D, YYYY - Month D, YYYY"
    if not period_start:
        m = re.search(
            r"([A-Za-z]+\s+\d{1,2},\s*\d{4})\s*[-–to]+\s*([A-Za-z]+\s+\d{1,2},\s*\d{4})",
            text,
        )
        if m:
            for fmt in ("%B %d, %Y", "%b %d, %Y"):
                try:
                    period_start = datetime.strptime(m.group(1), fmt)
                    period_end = datetime.strptime(m.group(2), fmt)
                    break
                except ValueError:
                    continue

    # ----- account number ----------------------------------------------------
    # "Account number:" then on next line: "129442807747"
    m = re.search(r"Account\s+number:?\s*\n+\s*(\d{10,16})", text)
    if not m:
        m = re.search(r"Account\s+number:?\s*(\d{10,16})", text)
    if m:
        account_id = m.group(1)

    # ----- service rows ------------------------------------------------------
    # Consolidated bill structure:
    #   ┌─ "Detail for Consolidated Bill" — totals across linked accounts (USE THIS)
    #   ├─ "Detail for Linked Account 891..." — same services itemised per account (SKIP)
    #   └─ "Detail for Linked Account 129..." — (SKIP)
    # If the PDF has no consolidated header (single-account bill), parse everything.
    has_consolidated = "Detail for Consolidated Bill" in text
    in_target_section = not has_consolidated  # default ON for single-account bills

    LINKED_ACCOUNT_HEADER_RE = re.compile(r"^.+?\(\d{10,16}\)$")
    ACCOUNT_ROLLUP_RE = re.compile(r"^Account\s+\d{10,16}\s+total", re.IGNORECASE)

    seen_services: dict[str, float] = {}
    for raw_line in text.splitlines():
        rl = raw_line.strip()
        if not rl:
            continue
        if "Detail for Consolidated Bill" in rl:
            in_target_section = True
            continue
        if "Detail for Linked Account" in rl:
            in_target_section = False
            continue
        if not in_target_section:
            continue

        m = SERVICE_LINE_RE.match(rl)
        if not m:
            continue
        svc = m.group("svc").strip().rstrip(",")
        svc_low = svc.lower()
        if svc_low in PDF_SUBLINE_LABELS:
            continue
        if any(svc_low.startswith(k) for k in PDF_SKIP_PREFIXES):
            continue
        if LINKED_ACCOUNT_HEADER_RE.match(svc):
            continue
        if ACCOUNT_ROLLUP_RE.match(svc):
            continue
        cost = to_float(m.group("cost"))
        if cost <= 0:
            continue
        canonical = canonical_service(svc)
        # Same service header may appear once on the consolidated page only,
        # but PDF text extraction can repeat lines across pages — keep max.
        if canonical in seen_services:
            seen_services[canonical] = max(seen_services[canonical], cost)
        else:
            seen_services[canonical] = cost

    for svc, cost in seen_services.items():
        lines.append(ParsedLine(service=svc, cost=cost, usage_date=period_start))
        total += cost

    if not lines:
        raise ValueError(
            "Could not extract any service-level charges from this PDF. "
            "Try uploading the AWS Cost & Usage Report CSV instead."
        )

    return ParseResult(
        lines=lines,
        period_start=period_start,
        period_end=period_end,
        currency=currency,
        account_id=account_id,
        total_cost=total,
        source_format="pdf",
        cloud="aws",
    )


# ----- pasted text fallback --------------------------------------------------

def parse_pasted_summary(text: str, cloud: str = "aws") -> ParseResult:
    """Accept lines like 'Amazon EC2  1234.56' or 'Compute Engine: $1,234.56'."""
    lines: list[ParsedLine] = []
    total = 0.0
    for raw in text.splitlines():
        rl = raw.strip().rstrip(",")
        if not rl:
            continue
        m = re.match(
            r"^(?P<svc>[A-Za-z][A-Za-z0-9 \-\(\)/]+?)\s*[:|\t]?\s*\$?\s*(?P<cost>[\d,]+(?:\.\d{1,2})?)\s*$",
            rl,
        )
        if not m:
            continue
        cost = to_float(m.group("cost"))
        if cost <= 0:
            continue
        lines.append(ParsedLine(service=canonical_for(cloud, m.group("svc")), cost=cost))
        total += cost
    if not lines:
        raise ValueError("Could not parse any 'Service  Cost' rows from the pasted text.")
    return ParseResult(
        lines=lines, period_start=None, period_end=None, currency="USD",
        account_id=None, total_cost=total, source_format="paste", cloud=cloud,
    )
