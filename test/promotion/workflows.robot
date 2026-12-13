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
    And Both Rook Phases Should Check The Same Image And Retain Their Reports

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

The Workflow Files Are Listed
    ${files}=    List Files In Directory    ${CURDIR}/../../.github/workflows
    VAR    ${workflows}    ${files}    scope=TEST

The Publisher Should Be Absent
    [Arguments]    ${filename}
    Should Not Contain    ${workflows}    ${filename}
