import { emailSenderRoleName } from 'roles.bicep'

@description('Lets the notebooks send email without a broad built-in role. Only an administrator can create roles.')
param prefix string

resource emailSender 'Microsoft.Authorization/roleDefinitions@2022-04-01' = {
  name: emailSenderRoleName(subscription().subscriptionId, prefix)
  properties: {
    roleName: 'KPI email sender ${prefix} ${take(uniqueString(subscription().id), 6)}'
    description: 'Send email through Azure Communication Services with an Entra identity.'
    type: 'CustomRole'
    permissions: [
      {
        actions: [
          'Microsoft.Communication/CommunicationServices/Read'
          'Microsoft.Communication/CommunicationServices/Write'
          'Microsoft.Communication/EmailServices/Write'
        ]
        notActions: []
        dataActions: []
        notDataActions: []
      }
    ]
    assignableScopes: [resourceGroup().id]
  }
}
