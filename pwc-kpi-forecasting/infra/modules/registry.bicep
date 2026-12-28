import { roles } from 'roles.bicep'

@description('Holds copies of public code images only, so it uses Microsoft-managed keys.')
param name string
param location string
param tags object
param logAnalyticsWorkspaceId string
param access { principalId: string, role: 'acrPull' | 'acrImporter' | 'contributor' | 'networkConnectionApprover' }[]

resource registry 'Microsoft.ContainerRegistry/registries@2023-11-01-preview' = {
  name: name
  location: location
  tags: tags
  sku: { name: 'Premium' }
  properties: {
    adminUserEnabled: false
    anonymousPullEnabled: false
    dataEndpointEnabled: false
    publicNetworkAccess: 'Disabled'
    networkRuleBypassOptions: 'AzureServices'
    networkRuleSet: { defaultAction: 'Deny' }
    policies: { exportPolicy: { status: 'disabled' } }
  }
}

resource grants 'Microsoft.Authorization/roleAssignments@2022-04-01' = [
  for item in access: {
    name: guid(registry.id, item.principalId, item.role)
    scope: registry
    properties: {
      principalId: item.principalId
      principalType: 'ServicePrincipal'
      roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles[item.role])
    }
  }
]

resource registryLogs 'Microsoft.Insights/diagnosticSettings@2021-05-01-preview' = {
  name: 'to-log-analytics'
  scope: registry
  properties: { workspaceId: logAnalyticsWorkspaceId, logs: [{ categoryGroup: 'allLogs', enabled: true }] }
}

output id string = registry.id
output name string = registry.name
output loginServer string = registry.properties.loginServer
