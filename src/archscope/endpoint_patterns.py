"""Literal call names shared by endpoint extraction and application matching."""

import re

HTTP = re.compile(
    r"(?:requests|httpx|axios)\.(?:get|post|patch|put|delete|head)|fetch|file_get_contents|curl_init|wp_remote_get|wp_remote_post|wp_remote_request|wp_safe_remote_get|wp_safe_remote_post|wp_safe_remote_request"
)
DB = re.compile(
    r"(?:psycopg2?|asyncpg|mysql|pg|pymysql)\.connect|create_engine|PDO|createConnection"
)
