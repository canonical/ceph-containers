*** Settings ***
Documentation       Exercise the Squid edge writer with a loopback registry and simulated GitHub releases.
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
    [Template]    Edge Smoke Should Fail Without Admission Outputs
    pull
    inspect
    label
    dpkg-query
    package
    ceph
    version

Only Edge Aliases Move To The Qualified Digest
    Given Both Edge And Beta Start On Digest A
    When The Edge Writer Runs Successfully
    Then Every Edge Alias Should Point To    ${B}
    And Revision And Non-Edge Tags Should Be Unchanged
    And Only Edge Aliases Were Written
    And The Edge Receipt Should Identify    ${REV_B}    ${B}

A Build From An Older Stable Squid Commit Does Not Publish
    Given Both Edge And Beta Start On Digest A
    And Stable Squid Advances After Qualification
    When The Edge Writer Runs Successfully
    Then Every Edge Alias Should Point To    ${A}
    And No GitHub Release Calls Were Made

A Mismatched Revision Digest Does Not Publish
    Given Both Edge And Beta Start On Digest A
    And Publish Tested Digest    ${A}    ${REV_B}
    Then The Edge Writer Should Fail
    And Every Edge Alias Should Point To    ${A}
    And No GitHub Release Calls Were Made

Missing Inventory Does Not Publish
    Given Both Edge And Beta Start On Digest A
    And An Inventory File Is Missing
    Then The Edge Writer Should Fail
    And Every Edge Alias Should Point To    ${A}
    And No GitHub Release Calls Were Made

A Failed Inventory Upload Does Not Publish
    Given Both Edge And Beta Start On Digest A
    And Inventory Upload Fails
    Then The Edge Writer Should Fail
    And Every Edge Alias Should Point To    ${A}
    And No Receipt Should Be Ready To Publish

A Split Edge Update Can Be Retried While Main Is Unchanged
    Given Both Edge And Beta Start On Digest A
    And The Edge Compatibility Tag Write Fails
    When The Edge Writer Should Fail
    Then Tag Should Resolve To    squid-edge-amd64    ${B}
    And Tag Should Resolve To    squid-edge    ${A}
    And No Receipt Should Be Ready To Publish
    When The Edge Writer Runs Successfully
    Then Every Edge Alias Should Point To    ${B}
    And The Edge Receipt Should Identify    ${REV_B}    ${B}
    And The Draft Should Have Been Created Only Once

An Already Public Receipt Is Not Overwritten
    Given Both Edge And Beta Start On Digest A
    And The Edge Receipt Already Exists And Is Public
    Then The Edge Writer Should Fail
    And Every Edge Alias Should Point To    ${A}
    And No Receipt Should Be Ready To Publish

*** Keywords ***
Prepare Edge Publication
    Stage Two Revisions
    Configure Edge Fixture    ${REPO}    ${REV_B}    ${B}    ${TMP}

Both Edge And Beta Start On Digest A
    FOR    ${tag}    IN    squid-edge-amd64    squid-edge    squid-beta-amd64    squid-beta
        Publish Tested Digest    ${A}    ${tag}
    END

Every Edge Alias Should Point To
    [Arguments]    ${digest}
    FOR    ${tag}    IN    squid-edge-amd64    squid-edge
        Tag Should Resolve To    ${tag}    ${digest}
    END

Revision And Non-Edge Tags Should Be Unchanged
    Tag Should Resolve To    ${REV_A}    ${A}
    Tag Should Resolve To    ${REV_B}    ${B}
    FOR    ${tag}    IN    squid-beta-amd64    squid-beta
        Tag Should Resolve To    ${tag}    ${A}
    END
    FOR    ${tag}    IN    @{UNRELATED_RELEASE_TAGS}
        Tag Should Resolve To    ${tag}    ${B}
    END
    ${tags}=    Run Checked    crane    ls    ${REPO}
    ${actual}=    Split To Lines    ${tags}
    ${expected}=    Create List    ${REV_A}    ${REV_B}    @{UNRELATED_RELEASE_TAGS}
    ...    squid-edge-amd64    squid-edge    squid-beta-amd64    squid-beta
    Should Be Equal    ${{sorted($actual)}}    ${{sorted($expected)}}
