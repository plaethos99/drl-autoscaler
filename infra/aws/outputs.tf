output "instance_ids" {
  description = "Box name -> instance id"
  value       = merge({ loadgen = aws_instance.loadgen.id }, { for name, box in aws_instance.app : name => box.id })
}

output "results_bucket" {
  value = aws_s3_bucket.results.bucket
}
