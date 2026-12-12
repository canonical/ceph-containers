*** Settings ***
Documentation       Exercise the Tentacle edge writer with a loopback registry and simulated GitHub releases.
Resource            registry.resource
Library             EdgeFixture.py
Suite Setup         Start Disposable Registry
Suite Teardown      Stop Disposable Registry
Test Setup          Prepare Edge Publication

*** Test Cases ***
Edge Smoke Tests The Staged Digest Rather Than The Edge Alias
    Given Both Edge And Beta Start On Digest A
    When Edge Smoke Runs Against The Staged Revision
    Then Edge Smoke Should Use Only The Staged Digest
    And Every Edge Alias Should Point To    ${A}

Failed Edge Smoke Does Not Hand A Digest To Admission
    FOR    ${fault}    IN    pull    inspect    label    dpkg-query    package    ceph    version
        Given The Edge Smoke Will Fail At    ${fault}
        When Edge Smoke Runs Against The Staged Revision
        Then Edge Smoke Should Fail Without Admission Outputs
    END

Only Edge Aliases Move To The Qualified Digest
    Given Both Edge And Beta Start On Digest A
    When Edge Publication Is Attempted
    Then The Edge Writer Should Succeed
    And Every Edge Alias Should Point To    ${B}
    And Revision And Non-Edge Tags Should Be Unchanged
    And Only Edge Aliases Were Written
    And The Edge Receipt Should Identify    ${REV_B}    ${B}

A Build From An Older Main Does Not Publish
    Given Both Edge And Beta Start On Digest A
    And Main Advances After Qualification
    When Edge Publication Is Attempted
    Then The Edge Writer Should Succeed
    And Every Edge Alias Should Point To    ${A}
    And No GitHub Release Calls Were Made

A Mismatched Revision Digest Does Not Publish
    Given Both Edge And Beta Start On Digest A
    And Publish Tested Digest    ${A}    ${REV_B}
    When Edge Publication Is Attempted
    Then The Edge Writer Should Fail
    And Every Edge Alias Should Point To    ${A}
    And No GitHub Release Calls Were Made

Missing Inventory Does Not Publish
    Given Both Edge And Beta Start On Digest A
    And An Inventory File Is Missing
    When Edge Publication Is Attempted
    Then The Edge Writer Should Fail
    And Every Edge Alias Should Point To    ${A}
    And No GitHub Release Calls Were Made

A Failed Inventory Upload Does Not Publish
    Given Both Edge And Beta Start On Digest A
    And Inventory Upload Fails
    When Edge Publication Is Attempted
    Then The Edge Writer Should Fail
    And Every Edge Alias Should Point To    ${A}
    And No Receipt Should Be Ready To Publish

A Split Edge Update Can Be Retried While Main Is Unchanged
    Given Both Edge And Beta Start On Digest A
    And The Edge Compatibility Tag Write Fails
    When Edge Publication Is Attempted
    Then The Edge Writer Should Fail
    And Tag Should Resolve To    tentacle-edge-amd64    ${B}
    And Tag Should Resolve To    tentacle-edge    ${A}
    And No Receipt Should Be Ready To Publish
    When Edge Publication Is Attempted
    Then The Edge Writer Should Succeed
    And Every Edge Alias Should Point To    ${B}
    And The Edge Receipt Should Identify    ${REV_B}    ${B}
    And The Draft Should Have Been Created Only Once

An Already Public Receipt Is Not Overwritten
    Given Both Edge And Beta Start On Digest A
    And The Edge Receipt Already Exists And Is Public
    When Edge Publication Is Attempted
    Then The Edge Writer Should Fail
    And Every Edge Alias Should Point To    ${A}
    And No Receipt Should Be Ready To Publish

*** Keywords ***
Prepare Edge Publication
    Stage Two Revisions
    Configure Edge Fixture    ${REPO}    ${REV_B}    ${B}    ${TMP}

Both Edge And Beta Start On Digest A
    FOR    ${tag}    IN    dev-edge-amd64    tentacle-edge-amd64    dev-edge    tentacle-edge    tentacle-beta-amd64    tentacle-beta
        Publish Tested Digest    ${A}    ${tag}
    END

Every Edge Alias Should Point To
    [Arguments]    ${digest}
    FOR    ${tag}    IN    dev-edge-amd64    tentacle-edge-amd64    dev-edge    tentacle-edge
        Tag Should Resolve To    ${tag}    ${digest}
    END

Revision And Non-Edge Tags Should Be Unchanged
    Tag Should Resolve To    ${REV_A}    ${A}
    Tag Should Resolve To    ${REV_B}    ${B}
    FOR    ${tag}    IN    tentacle-beta-amd64    tentacle-beta
        Tag Should Resolve To    ${tag}    ${A}
    END
    FOR    ${tag}    IN    @{UNRELATED_RELEASE_TAGS}
        Tag Should Resolve To    ${tag}    ${B}
    END
    ${tags}=    Run Checked    crane    ls    ${REPO}
    ${actual}=    Split To Lines    ${tags}
    ${expected}=    Create List    ${REV_A}    ${REV_B}    @{UNRELATED_RELEASE_TAGS}
    ...    dev-edge-amd64    tentacle-edge-amd64    dev-edge    tentacle-edge    tentacle-beta-amd64    tentacle-beta
    Should Be Equal    ${{sorted($actual)}}    ${{sorted($expected)}}
