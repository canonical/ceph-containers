*** Settings ***
Documentation    Qualify one public Ceph manifest before and after provisioning a disposable Rook cluster.
Library          Collections
Library          OperatingSystem
Library          ../scripts/rook_smoke.py    AS    Rook

*** Variables ***
${LINE}                   ${EMPTY}
${IMAGE}                  ${EMPTY}
${EVIDENCE}               ${OUTPUT DIR}
${DEPLOYMENT_VERIFIED}    ${False}
${MEMBERSHIP_VERIFIED}    ${False}
${MEMBERSHIP_WAIT}        4 minutes

*** Test Cases ***
The Public Manifest Qualifies For The Selected Release
    [Tags]    preflight
    Given the request names a release and a pinned canonical image
    When the registry serves the requested manifest
    Then the single-platform manifest matches the pinned digest
    And the linux amd64 Ceph build matches the release policy

Rook Deploys The Selected Operator And Runs The Pinned Ceph Image
    [Tags]    live
    Given the candidate passed manifest preflight
    When Rook brings the cluster, pool and five workloads online
    Then the cluster requests the pinned Ceph image and the approved operator is deployed
    And the ready monitor, manager, two OSDs and toolbox run the pinned manifest

The Qualified Ceph Daemons Join The Two OSD Cluster
    [Tags]    live
    Given the deployment passed image verification
    When the toolbox observes Ceph membership converge
    Then all daemons report the Ceph version verified at preflight

The Toolbox Reads Back The Exact Payload From The Qualified Pool
    [Tags]    live
    Given the cluster passed membership and version verification
    When the toolbox writes a known payload to a new RADOS object
    Then reading the object returns the exact bytes written

*** Keywords ***
The request names a release and a pinned canonical image
    ${policy}=    Rook.Release Policy    ${LINE}
    ${digest}=    Rook.Requested Digest    ${IMAGE}
    VAR    ${policy}    ${policy}    scope=TEST
    VAR    ${digest}    ${digest}    scope=TEST

The registry serves the requested manifest
    ${raw}=    Rook.Read Manifest    ${IMAGE}
    VAR    ${manifest}    ${raw}    scope=TEST

The single-platform manifest matches the pinned digest
    Rook.Verify Manifest    ${manifest}    ${digest}

The linux amd64 Ceph build matches the release policy
    ${version}=    Rook.Checked Image Version    ${IMAGE}    ${LINE}
    ${subject}=    Create Dictionary    image=${IMAGE}    line=${LINE}    version=${version}
    ...    rook=${policy.rook}    kubernetes=${policy.kubernetes}
    Create Directory    ${EVIDENCE}
    Create File    ${EVIDENCE}/version    ${version}\n
    Rook.Write Json    ${EVIDENCE}/preflight.json    ${subject}

The candidate passed manifest preflight
    ${raw}=    Get File    ${EVIDENCE}/preflight.json
    ${subject}=    Evaluate    json.loads($raw)    json
    Should Be Equal    ${subject}[image]    ${IMAGE}
    Should Be Equal    ${subject}[line]    ${LINE}
    ${policy}=    Rook.Release Policy    ${LINE}
    Should Be Equal    ${subject}[rook]    ${policy.rook}
    Should Be Equal    ${subject}[kubernetes]    ${policy.kubernetes}
    VAR    ${SUBJECT}    ${subject}    scope=SUITE

Rook brings the cluster, pool and five workloads online
    Rook.Kubectl    wait    --for=condition=Ready    cephcluster/my-cluster    --timeout=10m    timeout=620
    Rook.Kubectl    wait    --for=jsonpath={.status.phase}=Ready    cephblockpool/replicapool    --timeout=5m    timeout=320
    FOR    ${name}    IN    mon-a    mgr-a    osd-0    osd-1    tools
        Rook.Kubectl    wait    --for=create    deployment/rook-ceph-${name}    --timeout=2m    timeout=140
        Rook.Kubectl    rollout    status    deployment/rook-ceph-${name}    --timeout=3m    timeout=200
    END

The cluster requests the pinned Ceph image and the approved operator is deployed
    ${cluster}=    Rook.Kubectl    get    cephcluster/my-cluster    -o    jsonpath={.spec.cephVersion.image}
    ${operator}=    Rook.Kubectl    get    deploy/rook-ceph-operator    -o    jsonpath={.spec.template.spec.containers[0].image}
    Should Be Equal    ${cluster}    ${IMAGE}    CephCluster does not request the pinned manifest.
    Should Be Equal    ${operator}    docker.io/rook/ceph:${SUBJECT}[rook]    Unexpected Rook operator image.

The ready monitor, manager, two OSDs and toolbox run the pinned manifest
    ${pods}=    Rook.Kubectl Json    get    pods    -l    app in (rook-ceph-mon,rook-ceph-mgr,rook-ceph-osd,rook-ceph-tools)    -o    json
    ${images}=    Rook.Check Pods    ${IMAGE}    ${pods}
    Rook.Write Json    ${EVIDENCE}/running-images.json    ${images}
    VAR    ${DEPLOYMENT_VERIFIED}    ${True}    scope=SUITE

The deployment passed image verification
    Should Be True    ${DEPLOYMENT_VERIFIED}    Verify deployed and running images before checking Ceph.

The toolbox observes Ceph membership converge
    Wait Until Keyword Succeeds    ${MEMBERSHIP_WAIT}    5 seconds    Check Ceph Membership

Check Ceph Membership
    ${status}=    Rook.Kubectl Json    exec    deploy/rook-ceph-tools    --    ceph    status    -f    json
    Rook.Write Json    ${EVIDENCE}/ceph-status.json    ${status}
    Should Be True    $status["health"]["status"] in ("HEALTH_OK", "HEALTH_WARN")
    Length Should Be    ${status}[quorum]    1
    Should Be Equal    ${status}[mgrmap][available]    ${True}
    FOR    ${count}    IN    num_osds    num_up_osds    num_in_osds
        Should Be Equal    ${status}[osdmap][${count}]    ${2}    Expected two OSDs for ${count}.
    END

All daemons report the Ceph version verified at preflight
    Wait Until Keyword Succeeds    ${MEMBERSHIP_WAIT}    5 seconds    Check Daemon Versions
    VAR    ${MEMBERSHIP_VERIFIED}    ${True}    scope=SUITE

Check Daemon Versions
    ${versions}=    Rook.Kubectl Json    exec    deploy/rook-ceph-tools    --    ceph    versions    -f    json
    Rook.Write Json    ${EVIDENCE}/ceph-versions.json    ${versions}
    ${reported}=    Get Dictionary Keys    ${versions}[overall]
    Length Should Be    ${reported}    1    Expected exactly one reported Ceph version.
    Should Start With    ${reported}[0]    ceph version ${SUBJECT}[version]${SPACE}    Wrong running Ceph version.
    FOR    ${role}    ${count}    IN    mon    ${1}    mgr    ${1}    osd    ${2}    overall    ${4}
        ${expected}=    Create Dictionary    ${reported}[0]    ${count}
        Should Be Equal    ${versions}[${role}]    ${expected}    Incomplete or inconsistent ${role} version report.
    END

The cluster passed membership and version verification
    Should Be True    ${MEMBERSHIP_VERIFIED}    Verify Ceph membership and version before writing to the pool.

The toolbox writes a known payload to a new RADOS object
    ${name}=    Evaluate    "qualification-" + uuid.uuid4().hex    uuid
    ${payload}=    Convert To Bytes    ${IMAGE}\n
    Rook.Write Rados Object    ${name}    ${payload}
    VAR    ${object}    ${name}    scope=TEST
    VAR    ${expected}    ${payload}    scope=TEST

Reading the object returns the exact bytes written
    ${actual}=    Rook.Read Rados Object    ${object}
    Should Be Equal    ${actual}    ${expected}    RADOS readback differs from the original payload.
