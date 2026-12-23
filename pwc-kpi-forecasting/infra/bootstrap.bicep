import { emailSenderRoleName } from 'modules/roles.bicep'

targetScope = 'subscription'

@description('Run once per environment by an administrator (Owner), never by a workflow.')
param environmentName 'dev' | 'stage' | 'prod'
param location string

@minLength(2)
@maxLength(5)
param workload string = 'kpi'

@description('owner/name of the GitHub repository.')
param githubRepository string

@description('Change it only if the repository customises its OIDC subject, for example with immutable IDs.')
param oidcSubjectPrefix string = 'repo:${githubRepository}'

var prefix = '${workload}-${environmentName}'
var tags = { workload: 'pwc-kpi-forecasting', environment: environmentName, managedBy: 'bicep' }
var workloadGroups = concat(
  ['rg-${prefix}', 'rg-${prefix}-evaluator'],
  environmentName == 'prod' ? ['rg-${workload}-release'] : []
)

resource identityGroup 'Microsoft.Resources/resourceGroups@2024-03-01' = {
  name: 'rg-${prefix}-identity'
  location: location
  tags: tags
}

resource groups 'Microsoft.Resources/resourceGroups@2024-03-01' = [
  for name in workloadGroups: { name: name, location: location, tags: tags }
]

module identities 'modules/identities.bicep' = {
  name: 'identities-${environmentName}'
  scope: identityGroup
  params: {
    prefix: prefix
    location: location
    tags: tags
    environmentName: environmentName
    oidcSubjectPrefix: oidcSubjectPrefix
  }
}

module emailRole 'modules/emailRole.bicep' = {
  name: 'email-role-${environmentName}'
  scope: groups[0]
  params: { prefix: prefix }
}

module deployer 'modules/deployer.bicep' = [
  for (name, i) in workloadGroups: {
    name: 'deployer-${name}'
    scope: groups[i]
    params: {
      principalId: identities.outputs.deployerPrincipalId
      customRoles: i == 0 ? [emailSenderRoleName(subscription().subscriptionId, prefix)] : []
    }
  }
]

@description('Client IDs for the GitHub environments. They are identifiers, not secrets.')
output githubClientIds object = identities.outputs.githubClientIds
@description('Give this identity access to the Fabric workspace, and the portal identity to its SQL database.')
output fabricDeployerPrincipalId string = identities.outputs.fabricDeployerPrincipalId
output portalPrincipalId string = identities.outputs.portalPrincipalId
output portalClientId string = identities.outputs.portalClientId
output tenantId string = tenant().tenantId
output subscriptionId string = subscription().subscriptionId
