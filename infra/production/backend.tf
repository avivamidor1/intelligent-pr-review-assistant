# Remote state (D16): the bucket created by infra/bootstrap, under its own prefix.
# Literal values: a backend block can't use variables.
terraform {
  backend "gcs" {
    bucket = "aviv-517610-tfstate"
    prefix = "production"
  }
}
