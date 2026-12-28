import requests
PROJECT_ENDPOINT = "https://acct.services.ai.azure.com/api/projects/proj"
r = requests.get(f"{PROJECT_ENDPOINT}/agents?api-version=v1")
