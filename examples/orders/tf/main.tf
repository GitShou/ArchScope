resource "aws_dynamodb_table" "orders" {
  name = "orders"
  hash_key = "id"
  attribute {
    name = "id"
    type = "S"
  }
}
resource "aws_lambda_function" "create" {
  function_name = "create"
  handler = "create_order.handler"
  environment {
    variables = { TABLE_NAME = aws_dynamodb_table.orders.name }
  }
}
