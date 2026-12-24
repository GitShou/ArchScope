"""Build the offline Web icon subset from the AWS Architecture icon package."""

import base64
import hashlib
import json
import sys
import zipfile
from pathlib import Path

URL = "https://d1.awsstatic.com/onedam/marketing-channels/website/public/shared/architecture-icon-release/Icon-package_07312026.5846e92413caa21490223536cc97f1269e44fa92.zip"
NAMES = {
    "Account": "AWS-Account",
    "Region": "Region",
    "VPC": "Virtual-private-cloud-VPC",
    "Public": "Public-subnet",
    "Private": "Private-subnet",
    "EC2": "Amazon-EC2",
    "Network": "Amazon-Virtual-Private-Cloud",
    "Lambda": "AWS-Lambda",
    "DynamoDB": "Amazon-DynamoDB",
    "DocDB": "Amazon-DocumentDB",
    "RDS": "Amazon-RDS",
    "ElastiCache": "Amazon-ElastiCache",
    "CloudWatch": "Amazon-CloudWatch",
    "AutoScaling": "Amazon-EC2-Auto-Scaling",
    "ECR": "Amazon-Elastic-Container-Registry",
    "EKS": "Amazon-Elastic-Kubernetes-Service",
    "ECS": "Amazon-Elastic-Container-Service",
    "IAM": "AWS-Identity-and-Access-Management",
    "Cognito": "Amazon-Cognito",
    "S3": "Amazon-Simple-Storage-Service",
    "Volume": "Amazon-Elastic-Block-Store",
    "SNS": "Amazon-Simple-Notification-Service",
    "SQS": "Amazon-Simple-Queue-Service",
    "Events": "Amazon-EventBridge",
    "Scheduler": "Amazon-EventBridge",
    "StepFunctions": "AWS-Step-Functions",
    "SSM": "AWS-Systems-Manager",
    "OpenSearchService": "Amazon-OpenSearch-Service",
    "OpenSearchServerless": "Amazon-OpenSearch-Service",
    "WAFv2": "AWS-WAF",
    "ElasticLoadBalancingV2": "Elastic-Load-Balancing",
    "Route53": "Amazon-Route-53",
    "CloudFront": "Amazon-CloudFront",
    "ApiGateway": "Amazon-API-Gateway",
    "EFS": "Amazon-EFS",
}


def main():
    source = Path(sys.argv[1])
    if (
        hashlib.sha256(source.read_bytes()).hexdigest()
        != "d2d166c453526471749d520e0db022c459abef759d2946cf2dd1d1c992dc6526"
    ):
        raise ValueError("unexpected package")
    with zipfile.ZipFile(source) as archive:
        files = {Path(n).name: n for n in archive.namelist() if n.startswith("Architecture-")}
        data = {}
        for key, name in NAMES.items():
            f = name + "_32.png"
            data[key] = (
                "data:image/png;base64,"
                + base64.b64encode(archive.read(files.get(f) or files["Arch_" + f])).decode()
            )
        Path("frontend/src/icons.ts").write_text(
            "export const icons:Record<string,string>=" + json.dumps(data) + ";\n", encoding="utf-8"
        )


if __name__ == "__main__":
    main()
