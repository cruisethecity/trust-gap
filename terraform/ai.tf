###############################################################################
# The model
#
# On public human arm runs the opener can ask a model to name the door to
# close. See src/trust_gap/ai.py. The model only writes words. Nothing it
# says is carried out.
#
# The model is reached through an inference profile: one name that AWS routes
# to the same model in a few regions, wherever there is room. Permission to
# call it has to name the profile and each model behind it, so both are read
# here and listed exactly. There is no wildcard.
#
# The switch is var.ai_enabled, off by default. The permission exists either
# way, so turning the switch on is a change to one setting and nothing else.
###############################################################################

data "aws_bedrock_inference_profile" "model" {
  inference_profile_id = var.ai_model_id
}

locals {
  model_arns = concat(
    [data.aws_bedrock_inference_profile.model.inference_profile_arn],
    [for model in data.aws_bedrock_inference_profile.model.models : model.model_arn],
  )
}
