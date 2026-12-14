*** Settings ***
Documentation     Qualify a Ceph image on three disposable Cephadm hosts.
Library           CephadmSteps.py
Resource          cephadm_image.resource
Resource          cephadm_health.resource
Suite Setup       Provision Cluster    ${IMAGE}    ${ROCK}    ${OUTPUT DIR}    ${RETAIN_ON_FAILURE}
Suite Teardown    Finalize Cluster    ${SUITE STATUS}
Test Setup        Start Scenario
Test Teardown     Finalize Scenario    ${TEST STATUS}

*** Variables ***
${IMAGE}                ${EMPTY}
${ROCK}                 ${EMPTY}
${RETAIN_ON_FAILURE}    0

*** Test Cases ***
Cluster Deployment
    Given the three Cephadm hosts are enrolled
    When all core daemons have started on the candidate image
    Then all three monitors are in quorum
    And the fixture ran the requested image    ${IMAGE}    ${OUTPUT DIR}/candidate.json
    And an active manager and the Cephadm backend are available
    And all three OSDs are up and in

RBD Data Round-Trip
    Given a replicated RBD pool
    When a known payload is imported into an RBD image
    Then exporting the RBD image returns the original payload

CephFS FUSE Round-Trip
    Given an active CephFS filesystem
    When a client writes and reads a file through the candidate FUSE mount
    Then the bytes read from CephFS match the payload

RGW S3 Round-Trip
    Given an authenticated S3 client creates a bucket over verified HTTPS
    When the S3 client uploads a known payload
    Then downloading the S3 object returns the original payload

NFS Round-Trip
    Given an NFS gateway exports CephFS
    When a client on another host mounts the export and writes a file
    Then the bytes read through NFS match the payload

Dashboard API
    Given the dashboard has HTTPS enabled and a test user
    When the test user authenticates with the dashboard over verified HTTPS
    Then the authenticated dashboard health API responds successfully

Prometheus Metrics
    Given the Prometheus manager module is enabled
    When the Prometheus endpoint is scraped
    Then the response contains the Ceph health metric

RBD Mirror Startup
    Given a replicated RBD pool with image mirroring enabled
    When an RBD mirror daemon is deployed
    Then the RBD mirror daemon is running the candidate image

CephFS Mirror Startup
    Given an active CephFS filesystem with snapshot mirroring enabled
    When a CephFS mirror daemon is deployed
    Then the CephFS mirror daemon is running the candidate image

iSCSI Gateway API
    Given a replicated RBD pool for iSCSI and a test API user
    When the iSCSI gateway is deployed on the candidate image
    Then the authenticated iSCSI configuration API returns a JSON object

The Cluster Finishes Healthy Without Daemon Or Manager Module Crashes
    Given the three Cephadm hosts are enrolled
    When Cephadm health is sampled after the feature tests
    Then the cluster is healthy and no crashes were recorded
