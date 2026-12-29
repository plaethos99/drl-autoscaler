variable "region" {
  description = "AWS region. The published results were measured in ap-southeast-2 (Sydney)."
  type        = string
  default     = "ap-southeast-2"
}

variable "project" {
  description = "Name prefix and value of the Project tag. The test boxes may only stop instances with this tag."
  type        = string
  default     = "drl-testbed"
}

variable "boxes" {
  description = "Application boxes to create: vm (Docker CPU quota) and/or k8s (k3s: number of pods, or in-place resize). Both use the one load generator, so only one test set can run at a time."
  type        = set(string)
  default     = ["vm", "k8s"]
  validation {
    condition     = length(var.boxes) > 0 && length(setsubtract(var.boxes, ["vm", "k8s"])) == 0
    error_message = "boxes may contain only vm and k8s, and at least one of them."
  }
}

variable "app_instance_type" {
  description = "Type of the vm and k8s boxes. The capacity values in agent/scripts/run_suite.sh hold for the default only."
  type        = string
  default     = "m7i-flex.large"
}

variable "loadgen_instance_type" {
  type    = string
  default = "t3.small"
}

variable "branch" {
  description = "Branch or tag of the repository that the boxes install."
  type        = string
  default     = "main"
}

variable "k3s_version" {
  description = "k3s release. In-place pod resize needs Kubernetes 1.35 or newer."
  type        = string
  default     = "v1.37.2+k3s1"
}

variable "dashboard_cidr" {
  description = "Address range that may open the demo dashboard (vm box, port 8501, plain HTTP with a login), e.g. 203.0.113.7/32. Empty = closed."
  type        = string
  default     = ""
}
