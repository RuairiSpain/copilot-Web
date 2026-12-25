ROUTING_MODE = "quality"  # model_subset configured on the deployment
resp = client.chat.completions.create(model="model-router", messages=msgs)
