# Remote state (D16; 06-m12-plan.md decision 9). Added after the first apply, which created the
# bucket with local state; `terraform init -migrate-state` then copied that state here.
# Literal values: a backend block can't use variables. infra/production uses prefix "production".
terraform {
  backend "gcs" {
    bucket = "aviv-517610-tfstate"
    prefix = "bootstrap"
  }
}
