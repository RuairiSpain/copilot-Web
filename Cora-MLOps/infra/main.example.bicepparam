using './main.bicep'

// Illustrative placeholders only. Copy to a local file and replace every value.
param location = '<approved-region>'
param tags = {
  owner: '<owner>'
  costCenter: '<cost-centre>'
}
param resourceGroups = {
  shared: '<shared-rg>'
  dev: '<dev-rg>'
  stage: '<stage-rg>'
  prod: '<prod-rg>'
}
param identityNames = {
  workspace: '<workspace-identity>'
  training: '<training-identity>'
  stage: '<stage-identity>'
  prod: '<prod-identity>'
  publisher: '<publisher-identity>'
}
param deployAml = false
param deployStage = false
param deployProd = false
param aml = {
  name: '<aml-workspace-name>'
  storageAccountId: '<aml-storage-resource-id>'
  keyVaultId: '<aml-key-vault-resource-id>'
  containerRegistryId: '<aml-registry-resource-id>'
  applicationInsightsId: '<aml-app-insights-resource-id>'
}
param stage = {
  planName: '<stage-plan-name>'
  appName: '<stage-function-name>'
  premiumSku: 'EP1'
  pythonVersion: '<approved-python-version>'
  integrationSubnetId: '<stage-integration-subnet-resource-id>'
  hostStorageAccountName: '<stage-host-storage-account>'
  contentShareName: '<stage-content-share>'
  contentShareSecretUri: '<stage-key-vault-secret-uri>'
}
param prod = {
  planName: '<prod-plan-name>'
  appName: '<prod-function-name>'
  premiumSku: 'EP1'
  pythonVersion: '<approved-python-version>'
  integrationSubnetId: '<prod-integration-subnet-resource-id>'
  hostStorageAccountName: '<prod-host-storage-account>'
  contentShareName: '<prod-content-share>'
  contentShareSecretUri: '<prod-key-vault-secret-uri>'
}
