targetScope = 'subscription'

@description('Approved Azure region for all new resources.')
@minLength(1)
param location string

@description('Four distinct, new or workload-owned resource group names in the current subscription.')
param resourceGroups {
  shared: string
  dev: string
  stage: string
  prod: string
}

@description('Required enterprise tags. Existing resource-group tags may be replaced by deployment.')
param tags object

@description('Distinct user-assigned managed identity names for workspace, training, stage, prod and publisher.')
param identityNames {
  workspace: string
  training: string
  stage: string
  prod: string
  publisher: string
}

@description('Create the AML workspace only after its existing dependencies and networking are approved.')
param deployAml bool = false

@description('Create the disabled STAGE Function App and Premium plan.')
param deployStage bool = false

@description('Create the disabled PROD Function App and Premium plan; this does not approve production activation.')
param deployProd bool = false

@description('AML workspace name and resource IDs of its existing dependencies. Values are used only when deployAml is true.')
param aml {
  name: string
  storageAccountId: string
  keyVaultId: string
  containerRegistryId: string
  applicationInsightsId: string
}

@description('STAGE Function settings. The content-share secret URI refers to a pre-existing Key Vault secret, not a secret value.')
param stage {
  planName: string
  appName: string
  premiumSku: 'EP1' | 'EP2' | 'EP3'
  pythonVersion: string
  integrationSubnetId: string
  hostStorageAccountName: string
  contentShareName: string
  contentShareSecretUri: string
}

@description('PROD Function settings; use resources and identity separate from STAGE.')
param prod {
  planName: string
  appName: string
  premiumSku: 'EP1' | 'EP2' | 'EP3'
  pythonVersion: string
  integrationSubnetId: string
  hostStorageAccountName: string
  contentShareName: string
  contentShareSecretUri: string
}

resource sharedRg 'Microsoft.Resources/resourceGroups@2024-03-01' = {
  name: resourceGroups.shared
  location: location
  tags: tags
}

resource devRg 'Microsoft.Resources/resourceGroups@2024-03-01' = {
  name: resourceGroups.dev
  location: location
  tags: tags
}

resource stageRg 'Microsoft.Resources/resourceGroups@2024-03-01' = {
  name: resourceGroups.stage
  location: location
  tags: tags
}

resource prodRg 'Microsoft.Resources/resourceGroups@2024-03-01' = {
  name: resourceGroups.prod
  location: location
  tags: tags
}

module workspaceIdentity 'modules/identity.bicep' = {
  name: 'workspace-identity'
  scope: devRg
  params: {
    name: identityNames.workspace
    location: location
    tags: tags
  }
}

module trainingIdentity 'modules/identity.bicep' = {
  name: 'training-identity'
  scope: devRg
  params: {
    name: identityNames.training
    location: location
    tags: tags
  }
}

module stageIdentity 'modules/identity.bicep' = {
  name: 'stage-identity'
  scope: stageRg
  params: {
    name: identityNames.stage
    location: location
    tags: tags
  }
}

module prodIdentity 'modules/identity.bicep' = {
  name: 'prod-identity'
  scope: prodRg
  params: {
    name: identityNames.prod
    location: location
    tags: tags
  }
}

module publisherIdentity 'modules/identity.bicep' = {
  name: 'publisher-identity'
  scope: sharedRg
  params: {
    name: identityNames.publisher
    location: location
    tags: tags
  }
}

module workspace 'modules/aml.bicep' = if (deployAml) {
  name: 'aml-workspace'
  scope: devRg
  params: {
    location: location
    tags: tags
    config: aml
    identityId: workspaceIdentity.outputs.id
  }
}

module stageFunction 'modules/function.bicep' = if (deployStage) {
  name: 'stage-function'
  scope: stageRg
  params: {
    location: location
    tags: tags
    config: stage
    identityId: stageIdentity.outputs.id
    identityClientId: stageIdentity.outputs.clientId
  }
}

module prodFunction 'modules/function.bicep' = if (deployProd) {
  name: 'prod-function'
  scope: prodRg
  params: {
    location: location
    tags: tags
    config: prod
    identityId: prodIdentity.outputs.id
    identityClientId: prodIdentity.outputs.clientId
  }
}

output identities object = {
  workspace: workspaceIdentity.outputs.id
  training: trainingIdentity.outputs.id
  stage: stageIdentity.outputs.id
  prod: prodIdentity.outputs.id
  publisher: publisherIdentity.outputs.id
}
output identityPrincipalIds object = {
  workspace: workspaceIdentity.outputs.principalId
  training: trainingIdentity.outputs.principalId
  stage: stageIdentity.outputs.principalId
  prod: prodIdentity.outputs.principalId
  publisher: publisherIdentity.outputs.principalId
}
output workspaceId string = deployAml ? workspace!.outputs.id : ''
output stageFunctionId string = deployStage ? stageFunction!.outputs.id : ''
output prodFunctionId string = deployProd ? prodFunction!.outputs.id : ''
