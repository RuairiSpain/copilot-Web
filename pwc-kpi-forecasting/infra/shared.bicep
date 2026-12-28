@description('The release store: Stage writes approved model bundles, Prod reads them. Deployed once.')
param location string = resourceGroup().location

@minLength(2)
@maxLength(5)
param workload string = 'kpi'
param retentionDays int = 2555

@description('Irreversible. Enable it only after the records owner approves the retention period.')
param lockReleases bool = false
param storageSku string = 'Standard_ZRS'

@description('The releaseAccess outputs of main.bicep for each environment.')
param stageTrainerPrincipalId string
param stageWorkspacePrincipalId string
param prodTrainerPrincipalId string
param prodWorkspacePrincipalId string

@minLength(1)
param alertEmails string[]

var tags = { workload: 'pwc-kpi-forecasting', environment: 'shared', managedBy: 'bicep' }

module monitoring 'modules/monitoring.bicep' = {
  name: 'monitoring'
  params: {
    prefix: '${workload}-release'
    location: location
    tags: tags
    retentionDays: 365
    alertEmails: alertEmails
  }
}

module releases 'modules/storage.bicep' = {
  name: 'releases'
  params: {
    name: 'st${workload}release${take(uniqueString(subscription().id, workload), 8)}'
    location: location
    tags: tags
    containers: ['releases']
    hierarchicalNamespace: false
    immutabilityDays: retentionDays
    lockImmutability: lockReleases
    softDeleteDays: 90
    sku: storageSku
    logAnalyticsWorkspaceId: monitoring.outputs.logAnalyticsWorkspaceId
    access: [
      { principalId: stageTrainerPrincipalId, container: 'releases', role: 'blobContributor' }
      { principalId: prodTrainerPrincipalId, container: 'releases', role: 'blobReader' }
    ]
    accountAccess: [
      { principalId: stageWorkspacePrincipalId, role: 'networkConnectionApprover' }
      { principalId: prodWorkspacePrincipalId, role: 'networkConnectionApprover' }
    ]
  }
}

@description('Set this as KPI_RELEASE_STORAGE_ID for Stage and Prod, then deploy both again.')
output releaseStorageId string = releases.outputs.id
