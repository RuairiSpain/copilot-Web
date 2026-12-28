// Built-in role IDs, checked against MicrosoftDocs/azure-docs.
@export()
var roles = {
  acrPull: '7f951dda-4ed3-4680-a7ca-43fe172d538d'
  acrImporter: '577a9874-89fd-4f24-9dbd-b5034d0ad23a'
  blobContributor: 'ba92f5b4-2d11-453d-a403-e96b0029c9fe'
  blobDelegator: 'db58b8e5-c6ad-4a2a-8342-4190687cbf4a'
  blobReader: '2a2b9908-6ea1-4ae2-8e65-a410df84e7d1'
  fileContributor: '69566ab7-960f-475b-8e7c-b3118f30c6bd'
  keyVaultAdministrator: '00482a5a-887f-4fb3-b363-3b7fe8e74483'
  keyVaultCryptoUser: 'e147488a-f6f5-4113-8e2d-b22465e65bf6'
  keyVaultSecretsUser: '4633458b-17de-408a-b874-0445c86b69e6'
  openAIUser: '5e0bd9bd-7b93-4f28-af87-19fc36ad61bd'
  mlDataScientist: 'f6c7c914-8db3-469d-8ca1-694a8f32e121'
  networkConnectionApprover: 'b556d68e-0be0-4f35-a333-ad7ee1ce17ea'
  managedIdentityOperator: 'f1a07417-d97a-45cb-824c-7a7467783830'
  rbacAdministrator: 'f58310d9-a9f6-439a-9e8d-f62e7b41a168'
  reader: 'acdd72a7-3385-48ef-bd42-f606fba81ae7'
  contributor: 'b24988ac-6180-42a0-ab88-20f7382dd24c'
}

// A custom role, so its ID belongs to one environment. emailRole.bicep creates it.
@export()
func emailSenderRoleName(subscriptionId string, prefix string) string =>
  guid(subscriptionId, prefix, 'kpi-email-sender')

// The only roles the deployment identity may grant or remove. RBAC and identity
// administration are deliberately absent.
@export()
var assignable = [
  roles.acrPull
  roles.acrImporter
  roles.blobContributor
  roles.blobDelegator
  roles.blobReader
  roles.fileContributor
  roles.keyVaultAdministrator
  roles.keyVaultCryptoUser
  roles.keyVaultSecretsUser
  roles.openAIUser
  roles.mlDataScientist
  roles.networkConnectionApprover
  roles.contributor
]
