###############################################################################
# The two screens, at a web address
#
# The play view and the big view are plain files in web/. Any browser can show
# them. But a browser only lets a page call the API if the page came from an
# address the API has agreed to, so the files need a fixed home.
#
# This gives them one. A private S3 bucket holds the files and a CloudFront
# distribution serves them over HTTPS. Nobody can read the bucket directly.
# Only this one distribution can, and the bucket policy says so.
#
# With this, a screen needs a browser and the address and nothing else. There
# is no server to start on the laptop that shows it, and any other laptop or
# phone can stand in for it.
#
# Two things are left out on purpose.
#
# - No access logs. A log of requests would hold visitors' addresses, and
#   this project stores nothing about visitors.
# - No caching. The files are tiny and they change between rehearsals, so
#   every load fetches the current copy. A stale screen on the day would
#   cost more than the few requests caching saves.
###############################################################################

locals {
  screens_dir = "${path.module}/../web"

  # Only these kinds of file are published. Anything else that ends up in the
  # folder, such as a file the operating system leaves behind, is not.
  screen_files = fileset(local.screens_dir, "*.{html,js,css,svg}")

  # What a browser is told each kind of file is.
  screen_types = {
    html = "text/html; charset=utf-8"
    js   = "text/javascript; charset=utf-8"
    css  = "text/css; charset=utf-8"
    svg  = "image/svg+xml"
  }

  # Content Security Policy: the list of places these pages may load things
  # from. Everything is refused unless it is named here.
  #
  #   scripts      only the files served beside the page
  #   styles       those files, styles written on the elements, and the
  #                font's stylesheet
  #   connections  the API
  #
  # The API is named by a pattern and not by its exact host. The API has to
  # be told this distribution's address, and this policy is part of the
  # distribution, so naming the exact API here would make each wait on the
  # other.
  screens_csp = join("; ", [
    "default-src 'none'",
    "script-src 'self'",
    "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com",
    "font-src https://fonts.gstatic.com",
    "img-src 'self' data:",
    "connect-src https://*.execute-api.${var.aws_region}.amazonaws.com",
    "base-uri 'none'",
    "frame-ancestors 'none'",
    "form-action 'none'",
    "upgrade-insecure-requests",
  ])
}

# ------------------------------------------------------------------ the files

resource "aws_s3_bucket" "screens" {
  bucket = "${var.project_name}-screens-${local.account_id}"
}

resource "aws_s3_bucket_public_access_block" "screens" {
  bucket = aws_s3_bucket.screens.id

  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_ownership_controls" "screens" {
  bucket = aws_s3_bucket.screens.id

  rule {
    object_ownership = "BucketOwnerEnforced"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "screens" {
  bucket = aws_s3_bucket.screens.id

  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

resource "aws_s3_object" "screens" {
  for_each = local.screen_files

  bucket = aws_s3_bucket.screens.id
  key    = each.value
  source = "${local.screens_dir}/${each.value}"

  # Changes whenever the file's contents change, which is what tells
  # Terraform to upload it again.
  source_hash = filemd5("${local.screens_dir}/${each.value}")

  content_type = local.screen_types[regex("[^.]+$", each.value)]

  # A browser may keep a copy but has to ask whether it is still current.
  cache_control = "no-cache"
}

# ---------------------------------------------------------------- the address

# How the distribution proves to the bucket that a request is its own.
resource "aws_cloudfront_origin_access_control" "screens" {
  name                              = "${var.project_name}-screens"
  description                       = "Lets the screens distribution read the screens bucket."
  origin_access_control_origin_type = "s3"
  signing_behavior                  = "always"
  signing_protocol                  = "sigv4"
}

# One of AWS's own ready made settings: keep nothing, always ask the bucket.
data "aws_cloudfront_cache_policy" "no_cache" {
  name = "Managed-CachingDisabled"
}

# Headers sent with every file. They tell the browser to refuse anything the
# pages were not built to do.
resource "aws_cloudfront_response_headers_policy" "screens" {
  name    = "${var.project_name}-screens"
  comment = "Security headers for the two screens."

  security_headers_config {
    strict_transport_security {
      access_control_max_age_sec = 31536000
      include_subdomains         = false
      preload                    = false
      override                   = true
    }

    content_type_options {
      override = true
    }

    frame_options {
      frame_option = "DENY"
      override     = true
    }

    referrer_policy {
      referrer_policy = "strict-origin-when-cross-origin"
      override        = true
    }

    content_security_policy {
      content_security_policy = local.screens_csp
      override                = true
    }
  }

  custom_headers_config {
    # The pages ask for no camera, microphone, location or payment.
    items {
      header   = "Permissions-Policy"
      value    = "camera=(), microphone=(), geolocation=(), payment=()"
      override = true
    }

    # Keeps the screens out of search results. They are for the table at the
    # expo, not for strangers to find and play.
    items {
      header   = "X-Robots-Tag"
      value    = "noindex, nofollow"
      override = true
    }
  }
}

resource "aws_cloudfront_distribution" "screens" {
  enabled             = true
  is_ipv6_enabled     = true
  comment             = "${var.project_name} screens"
  default_root_object = "play.html"
  price_class         = "PriceClass_100"
  http_version        = "http2and3"

  origin {
    origin_id                = "screens"
    domain_name              = aws_s3_bucket.screens.bucket_regional_domain_name
    origin_access_control_id = aws_cloudfront_origin_access_control.screens.id
  }

  default_cache_behavior {
    target_origin_id           = "screens"
    viewer_protocol_policy     = "redirect-to-https"
    allowed_methods            = ["GET", "HEAD"]
    cached_methods             = ["GET", "HEAD"]
    cache_policy_id            = data.aws_cloudfront_cache_policy.no_cache.id
    response_headers_policy_id = aws_cloudfront_response_headers_policy.screens.id
  }

  restrictions {
    geo_restriction {
      restriction_type = "none"
    }
  }

  # The address is the one CloudFront gives out, so CloudFront's own
  # certificate covers it. A name on another domain would need a certificate
  # of its own here.
  viewer_certificate {
    cloudfront_default_certificate = true
  }
}

# The bucket lets one reader in: this distribution, and no other, in this or
# any other AWS account.
data "aws_iam_policy_document" "screens_bucket" {
  statement {
    sid       = "OnlyThisDistributionMayRead"
    effect    = "Allow"
    actions   = ["s3:GetObject"]
    resources = ["${aws_s3_bucket.screens.arn}/*"]

    principals {
      type        = "Service"
      identifiers = ["cloudfront.amazonaws.com"]
    }

    condition {
      test     = "StringEquals"
      variable = "AWS:SourceArn"
      values   = [aws_cloudfront_distribution.screens.arn]
    }
  }
}

resource "aws_s3_bucket_policy" "screens" {
  bucket = aws_s3_bucket.screens.id
  policy = data.aws_iam_policy_document.screens_bucket.json

  depends_on = [aws_s3_bucket_public_access_block.screens]
}
