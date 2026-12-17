*** Settings ***
Documentation    Migrate one upstream cluster and exercise it until the lease nears expiry.
Library          StableSoak.py    WITH NAME    CephadmSteps
Test Teardown    Close Soak    ${TEST STATUS}

*** Variables ***
${LINE}          ${EMPTY}
${UPSTREAM}      ${EMPTY}
${ROCK}          ${EMPTY}
${JOB}           ${EMPTY}
${EXPIRES}       ${EMPTY}

*** Test Cases ***
All Ceph Services Preserve Data Through Migration And Repeated Workloads
    Given A Fresh Upstream Cluster With Persistent Workloads
    When Cephadm Migrates Each Service To The Pinned ROCK
    Then All Workloads Keep Working On The Same Cluster Until Teardown

*** Keywords ***
A Fresh Upstream Cluster With Persistent Workloads
    Open Soak    ${LINE}    ${UPSTREAM}    ${ROCK}    ${JOB}    ${EXPIRES}    ${OUTPUT DIR}
    Require Check    Provision Upstream
    Require Check    Configure Upstream Services
    Require Check    Seed And Inventory Upstream Services
    Check The Service Workloads
    Require Successful Phase

Configure Upstream Services
    The three Cephadm hosts are enrolled
    An active manager and the Cephadm backend are available
    A replicated RBD pool
    The RBD pool has three replicas
    A known payload is imported into an RBD image
    An active CephFS filesystem
    An authenticated S3 client creates a bucket over verified HTTPS
    The S3 client uploads a known payload
    An NFS gateway exports CephFS
    A client on another host mounts the export and writes a file
    The dashboard has HTTPS enabled and a test user
    The Prometheus manager module is enabled
    A replicated RBD pool with image mirroring enabled
    An RBD mirror daemon is deployed
    An active CephFS filesystem with snapshot mirroring enabled
    A CephFS mirror daemon is deployed
    A replicated RBD pool for iSCSI and a test API user
    The iSCSI gateway is deployed on the candidate image

Cephadm Migrates Each Service To The Pinned ROCK
    Start Phase    migration
    Require Check    Roll All Daemons To The ROCK
    Require Check    Verify Migrated Cluster And Original Data
    Check The Service Workloads
    Require Successful Phase

Check The Service Workloads
    FOR    ${check}    IN    Verify RBD Data    Verify CephFS Data    Verify S3 Data    Verify NFS Data
    ...    Verify Dashboard Access    Verify Prometheus Health Metric
    ...    Verify RBD Mirror    Verify CephFS Mirror    Verify iSCSI Access
        Run And Record    ${check}
    END

Require Check
    [Arguments]    ${check}
    ${status}=    Run And Record    ${check}
    Should Be Equal    ${status}    PASS    ${check} failed

Run And Record
    [Arguments]    ${check}
    ${status}    ${detail}=    Run Keyword And Ignore Error    ${check}
    Record Check    ${check}    ${status}
    RETURN    ${status}

Verify Dashboard Access
    The test user authenticates with the dashboard over verified HTTPS
    The authenticated dashboard health API responds successfully

Verify Prometheus Health Metric
    The Prometheus endpoint is scraped
    The response contains the Ceph health metric

Verify RBD Mirror
    The RBD mirror daemon is running the candidate image

Verify CephFS Mirror
    The CephFS mirror daemon is running the candidate image

Verify iSCSI Access
    The authenticated iSCSI configuration API returns a JSON object

All Workloads Keep Working On The Same Cluster Until Teardown
    WHILE    ${TRUE}    limit=NONE
        ${ready}=    Start Next Round
        IF    not $ready    BREAK
        ${ready}=    Run And Record    Verify Cluster Identity And Health
        IF    $ready == 'PASS'
            Run And Record    Exercise Candidate RADOS Workload
            ${safe}=    Run And Record    Verify Final Identity And Health
            IF    $safe == 'PASS'    Check The Service Workloads
        END
        Finish Round
    END
    Require All Rounds Passed
