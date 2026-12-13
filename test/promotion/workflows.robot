*** Settings ***
Documentation    Verify the release policy in the workflow definitions used by GitHub Actions.
Library          OperatingSystem
Library          Collections
Library          WorkflowSteps.py

*** Test Cases ***
Legacy Publishers Cannot Move Release Tags
    Given Directory Should Exist    ${CURDIR}/../../.github/workflows
    When The Workflow Files Are Listed
    Then The Publisher Should Be Absent    publish_release.yaml
    And The Publisher Should Be Absent    publish_hotfix.yaml

Pull Requests Check Promotion Without Registry Write Access
    Given The Workflow File    build_and_test.yaml
    When The Workflow Is Parsed
    Then Pull Requests Run The Registry Suite Read Only

Canary And Edge Builds Use Local Rockcraft On Standard Runners
    FOR    ${file}    ${job}    ${runner}    IN
    ...    build_and_test.yaml    build-rock             ubuntu-latest
    ...    publish_edge.yaml      release_to_registry    ubuntu-22.04
        Given The Workflow File    ${file}
        When The Workflow Is Parsed
        Then The Build Uses Local Rockcraft    ${job}    ${runner}
    END

The Reusable Cephadm Suite Uses The Caller Image Without Rebuilding
    Given The Workflow File    cephadm_feature_smoke.yaml
    When The Workflow Is Parsed
    Then Only Manual And Reusable Calls Can Supply The Image
    And The LXD Job Tests The Supplied Image And Retains Diagnostics

Only A Verified Edge Image Gets A Receipt
    Given The Workflow File    publish_edge.yaml
    When The Workflow Is Parsed
    Then Only Main Can Start The Edge Writer
    And Edge Admission Requires A Successful Registry Preflight
    And Admission Uses The Digest Verified Before Publication
    And Only An Admitted Release Can Publish Its Receipt

Rook Verifies The Manifest Before Provisioning And Keeps Both Reports
    Given The Workflow File    rook_image_smoke.yaml
    When The Workflow Is Parsed
    Then The Rook Preflight Should Gate Cluster Setup
    And Cluster Setup Uses The Selected Kubernetes Version For Both Client And Server
    And Both Rook Phases Should Check The Same Image And Retain Their Reports

Quincy Uses An Isolated Docker Node With Both Test Disks
    Given The Workflow File    rook_image_smoke.yaml
    When The Workflow Is Parsed
    Then Only Quincy Uses The Docker Driver For Beta
    And The Two Test Disks Are Prepared Before Minikube And Checked Before Rook

Beta Qualification Records Both Clients Against One Digest
    Given The Workflow File    qualify_beta.yaml
    When The Workflow Is Parsed
    Then Manual Qualification Is Read Only On Main
    And Cephadm And Rook Receive The Same Pinned Image
    And Evidence Records The Subject And Both Results Even On Failure

The Tentacle Pilot Publishes Only The Tested Digest
    Given The Workflow File    promote_tentacle_beta.yaml
    When The Workflow Is Parsed
    Then The Pilot Sends The Pinned Image To Cephadm
    And Only Main Can Publish After A Successful Smoke
    And Only The Writer Has Package Write Access

*** Keywords ***
The Build Uses Local Rockcraft
    [Arguments]    ${name}    ${runner}
    ${workflow}=    The Parsed Workflow
    ${job}=    Set Variable    ${workflow}[jobs][${name}]
    Should Be Equal    ${job}[runs-on]    ${runner}
    ${steps}=    Convert To String    ${job}[steps]
    Should Contain    ${steps}    canonical/setup-lxd@
    Should Contain    ${steps}    canonical/craft-actions/rockcraft-pack@
    Should Not Contain    ${steps}    remote-build
    Should Not Contain    ${steps}    LAUNCHPAD_CREDENTIALS

Only Manual And Reusable Calls Can Supply The Image
    ${workflow}=    The Parsed Workflow
    ${triggers}=    Get Dictionary Keys    ${workflow}[on]
    ${expected}=    Create List    workflow_call    workflow_dispatch
    Lists Should Be Equal    ${triggers}    ${expected}
    FOR    ${trigger}    IN    @{triggers}
        ${image}=    Set Variable    ${workflow}[on][${trigger}][inputs][image]
        Should Be Equal    ${image}[required]    true
        Should Be Equal    ${image}[type]    string
    END

The LXD Job Tests The Supplied Image And Retains Diagnostics
    ${workflow}=    The Parsed Workflow
    ${job}=    Set Variable    ${workflow}[jobs][CephadmFeatureSmoke]
    Should Be Equal    ${job}[runs-on]    self-hosted-linux-amd64-noble-large
    Dictionary Should Not Contain Key    ${job}    needs
    ${steps}=    Convert To String    ${job}[steps]
    Should Not Contain    ${steps}    rockcraft-pack
    Should Not Contain    ${steps}    actions/download-artifact
    ${smoke}=    Evaluate    next(s for s in $job["steps"] if s.get("name") == "Run multi-node feature smoke tests")
    Should Be Equal    ${smoke}[env][CEPH_IMAGE]    \${{ inputs.image }}
    Should Be Equal    ${smoke}[run]    uvx --with tox-uv tox -e cephadm-smoke
    Dictionary Should Not Contain Key    ${smoke}    continue-on-error
    ${evidence}=    Evaluate    next(s for s in $job["steps"] if "ceph-health-samples.jsonl" in s.get("run", ""))
    Should Contain    ${evidence}[run]    test -s output.xml
    Should Contain    ${evidence}[run]    test -s ceph-health-samples.jsonl
    ${upload}=    Evaluate    next(s for s in $job["steps"] if s.get("uses", "").startswith("actions/upload-artifact@"))
    Should Be Equal    ${upload}[if]    always()
    Should Be Equal    ${upload}[with][path]    ${smoke}[env][CEPH_LOG_DIR]
    Should Be Equal    ${upload}[with][if-no-files-found]    error

Only Quincy Uses The Docker Driver For Beta
    ${workflow}=    The Parsed Workflow
    ${steps}=    Set Variable    ${workflow}[jobs][smoke][steps]
    ${setup}=    Evaluate    next(s for s in $steps if s.get("uses") == "./.github/workflows/canary-test-config")
    Should Be Equal    ${setup}[with][minikube-driver]    \${{ inputs.line == 'quincy' && 'docker' || 'none' }}
    ${commands}=    The Canary Setup Steps
    ${server}=    Evaluate    next(s for s in $commands if "actions-setup-minikube@" in s.get("uses", ""))
    Should Be Equal    ${server}[with][driver]    \${{ inputs.minikube-driver }}

The Two Test Disks Are Prepared Before Minikube And Checked Before Rook
    ${workflow}=    The Parsed Workflow
    ${steps}=    Set Variable    ${workflow}[jobs][smoke][steps]
    ${disks}=    Evaluate    next(s for s in $steps if "losetup --find --show" in s.get("run", ""))
    ${setup}=    Evaluate    next(s for s in $steps if s.get("uses") == "./.github/workflows/canary-test-config")
    ${deploy}=    Evaluate    next(s for s in $steps if "deploy_cluster_with_custom_image" in s.get("run", ""))
    Should Be True    $steps.index($disks) < $steps.index($setup) < $steps.index($deploy)
    Should Contain    ${disks}[run]    ROOK_CEPH_DEVICES=%s,%s
    Should Contain    ${disks}[run]    GITHUB_ENV
    Should Be True    $deploy["run"].index("docker exec minikube stat") < $deploy["run"].index("deploy_operator_with_custom_image")
    Should Contain    ${deploy}[run]    useAllDevices: false
    Should Not Contain    ${deploy}[run]    if [[ "$KUBERNETES_VERSION" == v1.35.0 ]]

Cluster Setup Uses The Selected Kubernetes Version For Both Client And Server
    ${workflow}=    The Parsed Workflow
    ${steps}=    Set Variable    ${workflow}[jobs][smoke][steps]
    ${setup}=    Evaluate    next(s for s in $steps if s.get("uses") == "./.github/workflows/canary-test-config")
    Should Be Equal    ${setup}[with][kubernetes-version]    \${{ env.KUBERNETES_VERSION }}
    Should Be Equal    ${setup}[with][collector-admission]    \${{ env.KUBERNETES_VERSION == 'v1.35.0' && 'true' || 'false' }}
    ${deploy}=    Evaluate    next(s for s in $steps if 'deploy_cluster_with_custom_image' in s.get('run', ''))['run']
    Should Be True    $deploy.index('setup-rook-collector') < $deploy.index('deploy_operator_with_custom_image')
    Should Contain    ${deploy}    metricsDisabled: true
    ${commands}=    The Canary Setup Steps
    ${client}=    Evaluate    next(s for s in $commands if "kubectl.sha256" in s.get("run", ""))
    ${server}=    Evaluate    next(s for s in $commands if "actions-setup-minikube@" in s.get("uses", ""))
    Should Be True    $commands.index($client) < $commands.index($server)
    Should Be Equal    ${client}[env][KUBERNETES_VERSION]    \${{ inputs.kubernetes-version }}
    Should Be Equal    ${server}[with][kubernetes version]    \${{ inputs.kubernetes-version }}
    Should Contain    ${server}[with][start args]    inputs.collector-admission == 'true'
    Should Contain    ${server}[with][start args]    --extra-config=apiserver.feature-gates=MutatingAdmissionPolicy=true
    Should Contain    ${server}[with][start args]    --extra-config=apiserver.runtime-config=admissionregistration.k8s.io/v1beta1=true
    Should Contain    ${client}[run]    sha256sum --check
    Should Contain    ${client}[run]    GITHUB_PATH

The Workflow Files Are Listed
    ${files}=    List Files In Directory    ${CURDIR}/../../.github/workflows
    VAR    ${workflows}    ${files}    scope=TEST

The Publisher Should Be Absent
    [Arguments]    ${filename}
    Should Not Contain    ${workflows}    ${filename}
