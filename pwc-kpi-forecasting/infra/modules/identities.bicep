import { roles } from 'roles.bicep'

param prefix string
param location string
param tags object
param environmentName string
param oidcSubjectPrefix string

// One GitHub environment per duty, so each has its own reviewers and permissions.
var github = [
  { role: 'github-ops', environment: environmentName }
  { role: 'github-evaluator', environment: '${environmentName}-evaluator' }
  { role: 'github-infra', environment: '${environmentName}-infra' }
  { role: 'github-fabric', environment: '${environmentName}-fabric' }
]
var workloads = ['workspace', 'evaluator-workspace', 'trainer', 'scorer', 'evaluator', 'encryption', 'portal']

resource workloadIdentities 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = [
  for role in workloads: { name: 'id-${prefix}-${role}', location: location, tags: tags }
]

resource githubIdentities 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = [
  for item in github: { name: 'id-${prefix}-${item.role}', location: location, tags: tags }
]

resource federation 'Microsoft.ManagedIdentity/userAssignedIdentities/federatedIdentityCredentials@2023-01-31' = [
  for (item, i) in github: {
    parent: githubIdentities[i]
    name: 'github'
    properties: {
      issuer: 'https://token.actions.githubusercontent.com'
      subject: '${oidcSubjectPrefix}:environment:${item.environment}'
      audiences: ['api://AzureADTokenExchange']
    }
  }
]

// Attaching is allowed; changing an identity or its federated credentials is not.
resource attach 'Microsoft.Authorization/roleAssignments@2022-04-01' = [
  for (role, i) in workloads: {
    name: guid(workloadIdentities[i].id, 'github-infra', 'attach')
    scope: workloadIdentities[i]
    properties: {
      principalId: githubIdentities[2].properties.principalId
      principalType: 'ServicePrincipal'
      roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.managedIdentityOperator)
    }
  }
]

resource read 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(resourceGroup().id, prefix, 'github-infra', 'reader')
  properties: {
    principalId: githubIdentities[2].properties.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.reader)
  }
}

output deployerPrincipalId string = githubIdentities[2].properties.principalId
output githubClientIds object = {
  '${github[0].environment}': githubIdentities[0].properties.clientId
  '${github[1].environment}': githubIdentities[1].properties.clientId
  '${github[2].environment}': githubIdentities[2].properties.clientId
  '${github[3].environment}': githubIdentities[3].properties.clientId
}
output fabricDeployerPrincipalId string = githubIdentities[3].properties.principalId
output portalPrincipalId string = workloadIdentities[6].properties.principalId
output portalClientId string = workloadIdentities[6].properties.clientId
