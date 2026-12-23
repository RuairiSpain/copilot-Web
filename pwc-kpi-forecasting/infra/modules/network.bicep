@description('Private access for people and tools. Training runs in the Azure ML managed network, not here.')
param prefix string
param location string
param tags object
param addressPrefix string

@description('Networks (VPN, Bastion or jump host) that may reach the ML workspace endpoints.')
param operatorPrefixes string[]

@description('Networks that may reach the evaluator endpoints. Keep them different from operatorPrefixes.')
param evaluatorPrefixes string[]

@description('Networks of the people who use the dashboards.')
param portalPrefixes string[]

@description('Existing hub network to peer with. The hub side is created by its owner.')
param hubVirtualNetworkId string

@description('Resource group that already holds the private DNS zones; empty creates them here.')
param dnsZoneResourceGroupId string
param logAnalyticsWorkspaceId string

var zoneNames = {
  api: 'privatelink.api.azureml.ms'
  notebooks: 'privatelink.notebooks.azure.net'
  blob: 'privatelink.blob.${environment().suffixes.storage}'
  dfs: 'privatelink.dfs.${environment().suffixes.storage}'
  file: 'privatelink.file.${environment().suffixes.storage}'
  vault: 'privatelink.vaultcore.azure.net'
  sites: 'privatelink.azurewebsites.net'
  registry: 'privatelink${environment().suffixes.acrLoginServer}'
}
var createZones = empty(dnsZoneResourceGroupId)
var portalSubnet = cidrSubnet(addressPrefix, 26, 2)
var portalEndpointSubnet = cidrSubnet(addressPrefix, 26, 3)
var subnets = [
  { name: 'private-endpoints', index: 0, sources: operatorPrefixes, targets: [], delegation: '' }
  { name: 'evaluator-endpoints', index: 1, sources: evaluatorPrefixes, targets: [], delegation: '' }
  {
    name: 'portal'
    index: 2
    sources: []
    // The image, Entra ID and the Fabric SQL database. Nothing else is reachable.
    targets: [
      { name: 'registry', prefix: portalEndpointSubnet, ports: ['443'] }
      { name: 'entra', prefix: 'AzureActiveDirectory', ports: ['443'] }
      { name: 'sql', prefix: 'Sql', ports: ['1433', '11000-11999'] }
      { name: 'fabric', prefix: 'PowerBI', ports: ['1433', '11000-11999'] }
    ]
    delegation: 'Microsoft.Web/serverFarms'
  }
  {
    name: 'portal-endpoints'
    index: 3
    sources: concat(portalPrefixes, [portalSubnet])
    targets: []
    delegation: ''
  }
]

var denyRules = map(['Inbound', 'Outbound'], direction => {
  name: 'deny-${toLower(direction)}'
  properties: {
    priority: 4000
    direction: direction
    access: 'Deny'
    protocol: '*'
    sourceAddressPrefix: '*'
    sourcePortRange: '*'
    destinationAddressPrefix: '*'
    destinationPortRange: '*'
  }
})

resource rules 'Microsoft.Network/networkSecurityGroups@2024-05-01' = [
  for subnet in subnets: {
    name: 'nsg-${prefix}-${subnet.name}'
    location: location
    tags: tags
    properties: {
      securityRules: concat(
        empty(subnet.sources)
          ? []
          : [
              {
                name: 'allow-approved-clients'
                properties: {
                  priority: 100
                  direction: 'Inbound'
                  access: 'Allow'
                  protocol: 'Tcp'
                  sourceAddressPrefixes: subnet.sources
                  sourcePortRange: '*'
                  destinationAddressPrefix: '*'
                  destinationPortRange: '443'
                }
              }
            ],
        map(range(0, length(subnet.targets)), i => {
          name: 'allow-${subnet.targets[i].name}'
          properties: {
            priority: 200 + i
            direction: 'Outbound'
            access: 'Allow'
            protocol: 'Tcp'
            sourceAddressPrefix: '*'
            sourcePortRange: '*'
            destinationAddressPrefix: subnet.targets[i].prefix
            destinationPortRanges: subnet.targets[i].ports
          }
        }),
        denyRules
      )
    }
  }
]

resource network 'Microsoft.Network/virtualNetworks@2024-05-01' = {
  name: 'vnet-${prefix}'
  location: location
  tags: tags
  properties: {
    addressSpace: { addressPrefixes: [addressPrefix] }
    subnets: [
      for (subnet, i) in subnets: {
        name: subnet.name
        properties: {
          addressPrefix: cidrSubnet(addressPrefix, 26, subnet.index)
          defaultOutboundAccess: false
          // Without this, network security group rules do not apply to private endpoints.
          privateEndpointNetworkPolicies: 'Enabled'
          networkSecurityGroup: { id: rules[i].id }
          delegations: empty(subnet.delegation)
            ? []
            : [{ name: 'app-service', properties: { serviceName: subnet.delegation } }]
        }
      }
    ]
  }
}

resource peering 'Microsoft.Network/virtualNetworks/virtualNetworkPeerings@2024-05-01' = if (!empty(hubVirtualNetworkId)) {
  parent: network
  name: 'to-hub'
  properties: {
    remoteVirtualNetwork: { id: hubVirtualNetworkId }
    allowVirtualNetworkAccess: true
    allowForwardedTraffic: true
    allowGatewayTransit: false
    useRemoteGateways: false
  }
}

resource zones 'Microsoft.Network/privateDnsZones@2024-06-01' = [
  for zone in items(zoneNames): if (createZones) {
    name: zone.value
    location: 'global'
    tags: tags
  }
]

resource links 'Microsoft.Network/privateDnsZones/virtualNetworkLinks@2024-06-01' = [
  for (zone, i) in items(zoneNames): if (createZones) {
    parent: zones[i]
    name: 'link-${prefix}'
    location: 'global'
    tags: tags
    properties: { registrationEnabled: false, virtualNetwork: { id: network.id } }
  }
]

resource networkLogs 'Microsoft.Insights/diagnosticSettings@2021-05-01-preview' = [
  for (subnet, i) in subnets: {
    name: 'to-log-analytics'
    scope: rules[i]
    properties: {
      workspaceId: logAnalyticsWorkspaceId
      logs: [{ categoryGroup: 'allLogs', enabled: true }]
    }
  }
]

var zoneRoot = createZones ? resourceGroup().id : dnsZoneResourceGroupId

output virtualNetworkId string = network.id
output endpointSubnetId string = network.properties.subnets[0].id
output evaluatorSubnetId string = network.properties.subnets[1].id
output portalSubnetId string = network.properties.subnets[2].id
output portalEndpointSubnetId string = network.properties.subnets[3].id
output zoneIds object = toObject(
  items(zoneNames),
  zone => zone.key,
  zone => '${zoneRoot}/providers/Microsoft.Network/privateDnsZones/${zone.value}'
)
output zoneIdList string[] = map(
  items(zoneNames),
  zone => '${zoneRoot}/providers/Microsoft.Network/privateDnsZones/${zone.value}'
)
