*** Settings ***
Documentation    Select an alternate-day Beta publication before allocating a soak host.
Library          CandidateSchedule.py

*** Test Cases ***
Candidate Keeps A Two Day Interval Across Month And Year Boundaries
    FOR    ${day}    ${count}    IN
    ...    2026-12-18    3
    ...    2026-12-19    0
    ...    2026-12-30    3
    ...    2026-12-31    0
    ...    2027-01-01    3
    ...    2027-01-31    3
    ...    2027-02-01    0
    ...    2027-02-02    3
        Given A Candidate Trigger    schedule    ${day}
        When The Releases Are Planned
        Then Length Should Be    ${lines}    ${count}
        IF    ${count}
            And Should Be Equal    ${lines}    ${{['tentacle', 'squid', 'quincy']}}
        END
    END

A Manual Rehearsal Can Select One Release On An Intervening Day
    Given A Candidate Trigger    workflow_dispatch    2026-12-19    squid
    When The Releases Are Planned
    Then Should Be Equal    ${lines}    ${{['squid']}}

Current Candidate Skips Qualification Even If Old Reports Expired
    FOR    ${line}    IN    tentacle    squid    quincy
        Given A Candidate Channel    ${line}    equal
        When Candidate Is Selected
        Then Should Be Equal    ${selection}[state]    no-change
        And Should Be Equal    ${selection}[digest]    ${selection}[current]
        And The Publication Lookups Were
    END

A Manual Dry Run Forces Both Soaks Even For The Current Candidate
    Given A Candidate Channel    tentacle    equal
    And A Beta Record    123    3
    When Candidate Is Selected    ${True}
    Then Should Be Equal    ${selection}[state]    qualify
    And The Publication Lookups Were    tentacle/123/3

The Newest Verified Publication Is Eligible Immediately For Each Line
    FOR    ${line}    IN    tentacle    squid    quincy
        Given A Candidate Channel    ${line}    older
        And A Beta Record    120    1
        And A Beta Record    123    3
        And A Beta Record    125    1    expired
        And A Beta Record    126    1    branch
        And A Beta Record    127    1    fork
        When Candidate Is Selected
        Then Should Be Equal    ${selection}[state]    qualify
        And Should Be Equal    ${selection}[beta_run]    123
        And Should Be Equal    ${selection}[attempt]    3
        And The Publication Lookups Were    ${line}/123/3
    END

An Absent Candidate Can Use A Matching Publication From An Earlier Page
    Given A Candidate Channel    quincy
    And A Beta Record    123    3
    And A Beta Record    124    1
    When Candidate Is Selected
    Then Should Be Equal    ${selection}[state]    qualify
    And Should Be Equal    ${selection}[current]    absent
    And The Publication Lookups Were    quincy/124/1    quincy/123/3

An Unfinished Writer Does Not Hide A Verified Record For The Same Digest
    Given A Candidate Channel    tentacle
    And A Beta Record    123    3
    And A Beta Record    128    1
    When Candidate Is Selected
    Then Should Be Equal    ${selection}[beta_run]    123
    And The Publication Lookups Were    tentacle/128/1    tentacle/123/3

An Explicitly Pinned Unfinished Run Cannot Substitute An Earlier Publication
    Given A Candidate Channel    tentacle
    And A Beta Record    123    3
    When Selection Is Attempted    128    1
    Then Should Be Equal    ${status}    FAIL
    And Should Contain    ${error}    Beta run has not finished
    And The Publication Lookups Were    tentacle/128/1

A Manual Run Can Pin A Specific Publication Attempt
    Given A Candidate Channel    squid
    When Candidate Is Selected    ${True}    123    3
    Then Should Be Equal    ${selection}[state]    qualify
    And The Publication Lookups Were    squid/123/3

An Unverified Or Stale Publication Cannot Start A Soak
    FOR    ${state}    ${run}    ${attempt}    ${reason}    IN
    ...    split           123        3           Beta aliases disagree
    ...    inaccessible    123        3           lookup failed
    ...    absent          124        ${EMPTY}    no verified publication
    ...    absent          125        2           unverified Beta publication
    ...    absent          ${EMPTY}   ${EMPTY}    no verified publication
    ...    absent          ${EMPTY}   2           attempt requires a Beta run ID
        Given A Candidate Channel    tentacle    ${state}
        When Selection Is Attempted    ${run}    ${attempt}
        Then Should Be Equal    ${status}    FAIL
        And Should Contain    ${error}    ${reason}
    END

*** Keywords ***
The Releases Are Planned
    ${lines}=    Planned Lines
    VAR    ${lines}    ${lines}    scope=TEST

Candidate Is Selected
    [Arguments]    @{options}
    ${selection}=    Candidate Selection    @{options}
    VAR    ${selection}    ${selection}    scope=TEST

Selection Is Attempted
    [Arguments]    ${run}    ${attempt}
    ${status}    ${error}=    Run Keyword And Ignore Error    Candidate Selection    ${False}    ${run}    ${attempt}
    VAR    ${status}    ${status}    scope=TEST
    VAR    ${error}    ${error}    scope=TEST

The Publication Lookups Were
    [Arguments]    @{expected}
    ${lookups}=    Requested Publications
    Should Be Equal    ${lookups}    ${expected}
