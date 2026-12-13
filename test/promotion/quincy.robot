*** Settings ***
Documentation    Check the previous Quincy publisher before comparing the Beta and Edge admission dates.
Library          Collections
Library          quincy_fixture.py

*** Test Cases ***
A Verified Prior Publisher Allows An Expired Historical Inventory
    Given a previous Quincy Beta whose inventory has expired
    When the Quincy resolver compares Edge with Beta
    Then the newer Edge digest is eligible for qualification

A Failed Or Unrelated Prior Attempt Blocks Quincy Qualification
    FOR    ${field}    ${value}    IN
    ...    conclusion     failure
    ...    head_branch    main
    ...    run_attempt    ${1}
        Given a previous Quincy Beta whose inventory has expired
        And Set To Dictionary    ${history.previous}[run_data]    ${field}    ${value}
        When the Quincy resolver compares Edge with Beta
        Then qualification fails because the publisher is untrusted
    END

A Failed Receipt Job Blocks Quincy Qualification
    Given a previous Quincy Beta whose inventory has expired
    And Set To Dictionary    ${history.previous}[jobs][-1]    conclusion    failure
    When the Quincy resolver compares Edge with Beta
    Then Should Be Equal    ${status}    FAIL
    And Should Contain    ${result}    publisher jobs did not all succeed

*** Keywords ***
A previous Quincy Beta whose inventory has expired
    ${history}=    Quincy History
    VAR    ${history}    ${history}    scope=TEST

The Quincy resolver compares Edge with Beta
    ${status}    ${result}=    Run Keyword And Ignore Error    Resolve Quincy    ${history}
    VAR    ${status}    ${status}    scope=TEST
    VAR    ${result}    ${result}    scope=TEST

The newer Edge digest is eligible for qualification
    Should Be Equal    ${status}    PASS    ${result}
    Should Be Equal    ${result}[state]    qualify
    Should Be Equal    ${result}[previous]    ${history.previous}[pinned]
    Should Be Equal    ${result}[digest]    ${history.case}[pinned]

Qualification fails because the publisher is untrusted
    Should Be Equal    ${status}    FAIL
    Should Contain    ${result}    untrusted publisher run or attempt
