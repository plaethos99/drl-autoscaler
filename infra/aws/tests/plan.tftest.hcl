# Plans the testbed against a stand-in for AWS: no account and no cost.   terraform test
mock_provider "aws" {
  mock_data "aws_subnets" {
    defaults = { ids = ["subnet-b", "subnet-a"] }
  }
  mock_data "aws_ec2_instance_type_offerings" {
    defaults = { locations = ["ap-southeast-2a", "ap-southeast-2b"] }
  }
}

run "defaults" {
  command = plan
  assert {
    condition     = toset(keys(aws_instance.app)) == toset(["vm", "k8s"])
    error_message = "both application boxes are created by default"
  }
  assert {
    condition     = alltrue([for box in aws_instance.app : box.subnet_id == aws_instance.loadgen.subnet_id])
    error_message = "all boxes belong in one subnet"
  }
  assert {
    condition     = length(aws_security_group.testbed.ingress) == 1
    error_message = "nothing may be open to the internet by default"
  }
}

run "one_box_with_dashboard" {
  command = plan
  variables {
    boxes          = ["vm"]
    dashboard_cidr = "203.0.113.7/32"
  }
  assert {
    condition     = length(aws_instance.app) == 1 && length(aws_security_group.testbed.ingress) == 2
    error_message = "one box, and port 8501 for the given address"
  }
}

run "unknown_box_is_refused" {
  command = plan
  variables {
    boxes = ["lambda"]
  }
  expect_failures = [var.boxes]
}
