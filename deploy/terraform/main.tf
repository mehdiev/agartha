# A local Kubernetes cluster (kind, inside Docker) with Agartha on it. Needs Docker, kind, kubectl and Terraform.
#   docker build -t agartha:local .
#   cd deploy/terraform && terraform init && terraform apply
# Same addresses as docker compose, so stop that first. Remove everything with: terraform destroy
terraform {
  required_version = ">= 1.5"
  required_providers {
    kind = {
      source  = "tehcyx/kind"
      version = "~> 0.9"
    }
  }
}

locals {
  deploy     = abspath("${path.module}/..")
  kubeconfig = abspath("${path.module}/kubeconfig") # Kept here, so your own kubectl settings stay untouched.
  manifests  = sha1(join("", [for f in flatten([for p in ["*.yml", "*.yaml", "k8s/*", "grafana/**"] : tolist(fileset(local.deploy, p))]) : filesha1("${local.deploy}/${f}")]))
  ports      = { 30800 = 8000, 30500 = 5001, 30300 = 3000, 30900 = 9090 }
}

resource "kind_cluster" "agartha" {
  name            = "agartha"
  kubeconfig_path = local.kubeconfig
  wait_for_ready  = true

  kind_config {
    kind        = "Cluster"
    api_version = "kind.x-k8s.io/v1alpha4"

    node {
      role = "control-plane"

      dynamic "extra_port_mappings" {
        for_each = local.ports
        content {
          container_port = extra_port_mappings.key
          host_port      = extra_port_mappings.value
          listen_address = "127.0.0.1"
        }
      }
    }
  }
}

# kind has no registry, so the image is copied into the cluster before the manifests are applied.
resource "terraform_data" "app" {
  triggers_replace = [kind_cluster.agartha.id, local.manifests]

  provisioner "local-exec" {
    command = "kind load docker-image agartha:local --name ${kind_cluster.agartha.name}"
  }
  provisioner "local-exec" {
    command     = "kubectl apply -k .."
    working_dir = path.module
    environment = { KUBECONFIG = local.kubeconfig }
  }
  provisioner "local-exec" {
    command     = "kubectl -n agartha wait --for=condition=Available deployment --all --timeout=600s"
    environment = { KUBECONFIG = local.kubeconfig }
  }
}

output "app" {
  value = "http://localhost:8000"
}
