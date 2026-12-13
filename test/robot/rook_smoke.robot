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
${DEPLOYMENT_WAIT}        2 minutes
${CONVERGENCE_WAIT}       4 minutes
${POLL_INTERVAL}          5 seconds

*** Test Cases ***
The Public Manifest Qualifies For The Selected Release
    [Tags]    preflight
    Given the request names a release and a pinned canonical image
    When the registry serves the requested manifest
    Then the single-platform manifest matches the pinned digest
    And the linux amd64 Ceph build matches the release policy

An Available Rook Operator Runs The Approved Version And Deploys The Pinned Ceph Image
    [Tags]    live
    Given the candidate passed manifest preflight
    When Rook brings the operator, cluster, pool and five workloads online
    Then the cluster requests the pinned Ceph image
    And the deployment uses the release monitoring profile
    And the available operator runs the approved image and version    before-io
    And the node has an active crash collector
    And the ready monitor, manager, two OSDs and toolbox run the pinned manifest

The Qualified Ceph Daemons Form A Healthy Two OSD Cluster
    [Tags]    live
    Given the deployment passed image verification
    When the toolbox waits for Ceph membership, health and versions to converge
    Then the cluster has healthy membership and the expected daemon versions

RADOS Returns The Exact Payload And The Qualified Cluster Remains Healthy
    [Tags]    live
    Given the cluster passed membership and version verification
    When the toolbox writes and reads a known payload in a new RADOS object
    Then RADOS returns the exact bytes written
    And membership, health and daemon versions converge    after-io
    And the available operator runs the approved image and version    after-io
    And the five verified Ceph workloads still run the pinned manifest
    And the Tentacle exporter reports both OSD sockets up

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

Rook brings the operator, cluster, pool and five workloads online
    ${versions}=    Rook.Kubectl Json    --request-timeout=10s    version    -o    json    timeout=15
    Rook.Write Json    ${EVIDENCE}/kubernetes-versions.json    ${versions}
    Should Be Equal    ${versions}[clientVersion][gitVersion]    ${SUBJECT}[kubernetes]    Unexpected kubectl client version.
    Should Be Equal    ${versions}[serverVersion][gitVersion]    ${SUBJECT}[kubernetes]    Unexpected Kubernetes server version.
    Rook.Kubectl    wait    --for=condition=Ready    cephcluster/my-cluster    --timeout=10m    timeout=620
    Rook.Kubectl    wait    --for=jsonpath={.status.phase}=Ready    cephblockpool/replicapool    --timeout=5m    timeout=320
    FOR    ${name}    IN    operator    mon-a    mgr-a    osd-0    osd-1    tools
        ${deployment}=    Set Variable    deployment/rook-ceph-${name}
        Wait Until Keyword Succeeds    ${DEPLOYMENT_WAIT}    ${POLL_INTERVAL}
        ...    Rook.Kubectl    get    ${deployment}    -o    name    timeout=5
        Rook.Kubectl    rollout    status    ${deployment}    --timeout=3m    timeout=200
    END

The cluster requests the pinned Ceph image
    ${cluster}=    Rook.Kubectl    get    cephcluster/my-cluster    -o    jsonpath={.spec.cephVersion.image}
    Should Be Equal    ${cluster}    ${IMAGE}    CephCluster does not request the pinned manifest.

The deployment uses the release monitoring profile
    IF    $LINE != 'squid'    RETURN
    ${disabled}=    Rook.Kubectl    get    cephcluster/my-cluster    -o    jsonpath={.spec.monitoring.metricsDisabled}
    Should Be Equal    ${disabled}    true    Squid requires the no-metrics fixture.
    ${exporters}=    Rook.Kubectl    get    deployment    -l    app=rook-ceph-exporter    -o    name
    Should Be Empty    ${exporters}    The Squid fixture unexpectedly requested ceph-exporter.

The Tentacle exporter reports both OSD sockets up
    IF    $LINE != 'tentacle'    RETURN
    Wait Until Keyword Succeeds    ${DEPLOYMENT_WAIT}    ${POLL_INTERVAL}    Check Tentacle Exporter

Check Tentacle Exporter
    ${pods}=    Rook.Kubectl Json    get    pods    -l    app=rook-ceph-exporter    -o    json    timeout=10
    ${exporter}=    Rook.Check Exporter    ${IMAGE}    ${pods}
    ${samples}=    Rook.Exporter Socket Samples    ${exporter}[pod]
    Set To Dictionary    ${exporter}    samples=${samples}
    Rook.Write Json    ${EVIDENCE}/exporter.json    ${exporter}
    FOR    ${osd}    IN    osd.0    osd.1
        Dictionary Should Contain Key    ${samples}    ${osd}    Missing exporter gauge for ${osd}.
        Should Be Equal As Numbers    ${samples}[${osd}]    1    The exporter did not report ${osd} up.
    END

The available operator runs the approved image and version
    [Arguments]    ${phase}
    ${deployment}=    Rook.Kubectl Json    get    deployment/rook-ceph-operator    -o    json
    ${available}=    Evaluate    $deployment["status"].get("availableReplicas", 0)
    Should Be Equal As Integers    ${available}    1    Rook operator has no available replica.
    ${image}=    Set Variable    docker.io/rook/ceph:${SUBJECT}[rook]
    ${requested}=    Evaluate    next(c["image"] for c in $deployment["spec"]["template"]["spec"]["containers"] if c["name"] == "rook-ceph-operator")
    Should Be Equal    ${requested}    ${image}    Unexpected Rook operator image.
    ${pods}=    Rook.Kubectl Json    get    pods    -l    app=rook-ceph-operator    -o    json
    ${operator}=    Rook.Check Operator Pod    ${image}    ${pods}
    ${version}=    Rook.Kubectl    exec    pod/${operator}[pod]    -c    rook-ceph-operator    --    rook    version
    Set To Dictionary    ${operator}    version=${version}
    Rook.Write Json    ${EVIDENCE}/rook-operator-${phase}.json    ${operator}
    Should Contain    ${version.splitlines()}    rook: ${SUBJECT}[rook]    Wrong running Rook operator version.

The node has an active crash collector
    Wait Until Keyword Succeeds    ${DEPLOYMENT_WAIT}    ${POLL_INTERVAL}    Get Verified Crash Collector

Get Verified Crash Collector
    ${pods}=    Rook.Kubectl Json    get    pods    -l    app=rook-ceph-crashcollector    -o    json    timeout=10
    ${collector}=    Rook.Check Collector    ${IMAGE}    ${pods}
    RETURN    ${collector}

The local crash directory is empty
    [Arguments]    ${phase}
    ${collector}=    Get Verified Crash Collector
    ${probe}=    Get File    ${CURDIR}/../scripts/rook_crash_access.py
    ${access}=    Rook.Kubectl Json    exec    pod/${collector}[pod]    -c    ceph-crash    --
    ...    python3    -c    ${probe}    timeout=10
    Set To Dictionary    ${collector}    access=${access}
    Rook.Write Json    ${EVIDENCE}/crash-collector-${phase}.json    ${collector}
    # ceph-crash drops privileges on root startup. A root exec would test a different user.
    Should Not Be Equal As Integers    ${access}[uid]    0    Crash collector probe ran as root.
    FOR    ${path}    IN    spool    posted
        ${dir}=    Set Variable    ${access}[${path}]
        FOR    ${required}    IN    directory    read    write    search
            Should Be Equal    ${dir}[${required}]    ${True}
            ...    Crash collector cannot use ${path} (${required}) as ${access}[uid]:${access}[gid]. Image ceph account is ${access}[ceph_uid]:${access}[ceph_gid].
        END
    END
    Should Be Equal As Integers    ${access}[uid]    ${access}[ceph_uid]    Collector UID differs from the image account.
    Should Be Equal As Integers    ${access}[gid]    ${access}[ceph_gid]    Collector GID differs from the image account.
    # A new crash can be present on disk before ceph-crash posts the report.
    ${files}=    Rook.Kubectl    exec    pod/${collector}[pod]    -c    ceph-crash    --
    ...    find    /var/lib/ceph/crash    -type    f    -name    meta    -printf    .    timeout=10
    ${count}=    Get Length    ${files}
    Set To Dictionary    ${collector}    crash_files=${count}
    Rook.Write Json    ${EVIDENCE}/crash-collector-${phase}.json    ${collector}
    Should Be Empty    ${files}    Found ${count} local Ceph crash files on the Rook node.

The ready monitor, manager, two OSDs and toolbox run the pinned manifest
    Verify Running Ceph Workloads    running-images
    VAR    ${DEPLOYMENT_VERIFIED}    ${True}    scope=SUITE

The five verified Ceph workloads still run the pinned manifest
    Verify Running Ceph Workloads    running-images-after-io

Verify Running Ceph Workloads
    [Arguments]    ${filename}
    ${pods}=    Rook.Kubectl Json    get    pods    -l    app in (rook-ceph-mon,rook-ceph-mgr,rook-ceph-osd,rook-ceph-tools)    -o    json
    ${images}=    Rook.Check Pods    ${IMAGE}    ${pods}
    Rook.Write Json    ${EVIDENCE}/${filename}.json    ${images}

The deployment passed image verification
    Should Be True    ${DEPLOYMENT_VERIFIED}    Verify deployed and running images before checking Ceph.

The toolbox waits for Ceph membership, health and versions to converge
    ${result}    ${message}=    Run Keyword And Ignore Error    Membership, health and daemon versions converge    before-io
    VAR    ${convergence_result}    ${result}    scope=TEST
    VAR    ${convergence_message}    ${message}    scope=TEST

The cluster has healthy membership and the expected daemon versions
    Should Be Equal    ${convergence_result}    PASS    ${convergence_message}
    VAR    ${MEMBERSHIP_VERIFIED}    ${True}    scope=SUITE

Membership, health and daemon versions converge
    [Arguments]    ${phase}
    TRY
        Wait Until Keyword Succeeds    ${CONVERGENCE_WAIT}    ${POLL_INTERVAL}    Check Ceph Convergence    ${phase}
    FINALLY
        The local crash directory is empty    ${phase}
    END

Check Ceph Convergence
    [Arguments]    ${phase}
    ${status}=    Rook.Kubectl Json    exec    deploy/rook-ceph-tools    --    ceph    status    -f    json    timeout=10
    Rook.Write Json    ${EVIDENCE}/ceph-status-${phase}.json    ${status}
    ${crashes}=    Rook.Ceph Crashes
    Rook.Write Json    ${EVIDENCE}/ceph-crashes-${phase}.json    ${crashes}
    ${result}    ${pending}=    Run Keyword And Ignore Error    Rook.Pending Health Checks    ${status}[health]
    IF    $result == "FAIL"
        Fatal Error    ${pending}
    END
    IF    $crashes
        Fatal Error    Ceph recorded daemon or module crashes: ${crashes}
    END
    Should Be Empty    ${pending}    Ceph health has not converged: ${pending}
    Length Should Be    ${status}[quorum]    1
    Should Be Equal    ${status}[mgrmap][available]    ${True}
    FOR    ${count}    IN    num_osds    num_up_osds    num_in_osds
        Should Be Equal    ${status}[osdmap][${count}]    ${2}    Expected two OSDs for ${count}.
    END
    Check Daemon Versions    ${phase}

Check Daemon Versions
    [Arguments]    ${phase}
    ${versions}=    Rook.Kubectl Json    exec    deploy/rook-ceph-tools    --    ceph    versions    -f    json    timeout=10
    Rook.Write Json    ${EVIDENCE}/ceph-versions-${phase}.json    ${versions}
    ${reported}=    Get Dictionary Keys    ${versions}[overall]
    Length Should Be    ${reported}    1    Expected exactly one reported Ceph version.
    Should Start With    ${reported}[0]    ceph version ${SUBJECT}[version]${SPACE}    Wrong running Ceph version.
    FOR    ${role}    ${count}    IN    mon    ${1}    mgr    ${1}    osd    ${2}    overall    ${4}
        ${expected}=    Create Dictionary    ${reported}[0]    ${count}
        Should Be Equal    ${versions}[${role}]    ${expected}    Incomplete or inconsistent ${role} version report.
    END

The cluster passed membership and version verification
    Should Be True    ${MEMBERSHIP_VERIFIED}    Verify Ceph membership and version before writing to the pool.

The toolbox writes and reads a known payload in a new RADOS object
    ${name}=    Evaluate    "qualification-" + uuid.uuid4().hex    uuid
    ${payload}=    Convert To Bytes    ${IMAGE}\n
    Rook.Write Rados Object    ${name}    ${payload}
    ${actual}=    Rook.Read Rados Object    ${name}
    VAR    ${actual}    ${actual}    scope=TEST
    VAR    ${expected}    ${payload}    scope=TEST

RADOS returns the exact bytes written
    Run Keyword And Continue On Failure    Should Be Equal
    ...    ${actual}    ${expected}    RADOS readback differs from the original payload.
