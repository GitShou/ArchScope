resource "aws_vpc" "main" {
  count = 1
  cidr_block = "10.0.0.0/16"
}

locals {
  vpc_id = try(aws_vpc.main[0].id, null)
}

resource "aws_subnet" "private" {
  count = 2
  vpc_id = local.vpc_id
  cidr_block = cidrsubnet("10.0.0.0/16", 8, count.index)
}

resource "aws_route_table" "private" {
  vpc_id = local.vpc_id
}

resource "aws_route_table_association" "private" {
  count = 2
  subnet_id = element(aws_subnet.private[*].id, count.index)
  route_table_id = aws_route_table.private.id
}

