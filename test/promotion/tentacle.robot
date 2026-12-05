*** Settings ***
Documentation       Local registry contract for Tentacle, not a Ceph qualification suite.
Resource            registry.resource
Suite Setup         Start Disposable Registry
Suite Teardown      Stop Disposable Registry
Test Setup          Stage Two Revisions

*** Test Cases ***
Beta Finishes On Its Tested Digest After Edge Advances
    Given Revision Is Admitted To Edge    rev-a
    ${tested}=    Resolve Tag    tentacle-edge
    When Revision Is Admitted To Edge    rev-b
    And Publish Tested Digest    ${tested}    tentacle-beta
    Then Tag Should Resolve To    tentacle-beta    ${A}
    And Tag Should Resolve To    tentacle-edge    ${B}
    And Tag Should Resolve To    rev-a    ${A}
    And Tag Should Resolve To    rev-b    ${B}

An Unchanged Source Does Not Start Qualification
    Given Revision Is Admitted To Edge    rev-a
    And Publish Tested Digest    ${A}    tentacle-beta
    ${source}=    Resolve Tag    tentacle-edge
    ${destination}=    Resolve Tag    tentacle-beta
    IF    $source != $destination
        Fail    Unexpected qualification for an unchanged digest
    END
    Then Tag Should Resolve To    tentacle-beta    ${A}

*** Keywords ***
Revision Is Admitted To Edge
    [Arguments]    ${revision}
    ${tested}=    Resolve Tag    ${revision}
    Publish Tested Digest    ${tested}    tentacle-edge

Tag Should Resolve To
    [Arguments]    ${tag}    ${expected}
    ${observed}=    Resolve Tag    ${tag}
    Should Be Equal    ${observed}    ${expected}
