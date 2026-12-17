*** Settings ***
Documentation    Recheck Candidate evidence and observe writes without credentials or VMs.
Library          CandidatePublication.py
Library          Collections

*** Test Cases ***
A Scheduled Run Publishes Only Its Qualified Candidate Digest
    FOR    ${line}    IN    tentacle    squid    quincy
        ${run}=    Given A Qualified Beta    ${line}
        ${saved}=    When Run Candidate Writer
        Then Should Be Equal    ${saved}[mode]    written
        And Should Be True    ${saved}[verified]
        And Should Be Equal    ${saved}[alias]    ${line}-candidate
        And Should Be Equal    ${saved}[previous]    absent
        And Should Be Equal    ${saved}[digest]    ${run.digest}
        And Should Be Equal    ${saved}[qualification][artifact_id]    55
        And Should Be Equal    ${saved}[beta_id]    44
        And Should Be Equal    ${saved}[results][upgrade]    SKIP
        And Should Contain    ${saved}[skip_reason]    No same-series Stable
        And Should Be True    $run.writes == [$run.alias]
        And Should Be True    $run.tags == {**$run.initial, $run.alias: $run.digest}
        And Should Contain    ${run.summary}    ${run.digest}
    END

An Upgrade Keeps The Same Cluster And Probe Throughout The Recorded Soak
    ${run}=    Given A Qualified Beta    stable=20.2.3
    And Set To Dictionary    ${run.env}    GITHUB_EVENT_NAME=workflow_dispatch
    And Set To Dictionary    ${run.tags}    ${run.alias}    ${run.tags}[tentacle-stable]
    ${saved}=    When Run Candidate Writer
    Then Should Be Equal    ${saved}[results][upgrade]    PASS
    And Should Be Equal    ${saved}[previous]    ${run.tags}[tentacle-stable]
    And Should Be Equal    ${run.tags}[tentacle-candidate]    ${run.digest}
    And Should Be Equal    ${saved}[evidence]    ${run.record}[evidence]
    And Should Be True    $saved['evidence']['rook']['last'] < $saved['evidence']['upgrade']['first']
    And Should Be True    $saved['evidence']['upgrade']['last'] < $saved['evidence']['cephadm']['first']
    And Should Be Equal As Integers    ${saved}[evidence][cephadm][samples]    37
    And Should Be Equal As Integers    ${saved}[evidence][rook][samples]    37

A Writer Retry Can Verify An Earlier Attempt Without Rewriting Candidate
    ${run}=    Given A Qualified Beta    stable=same-digest
    And Set To Dictionary    ${run.tags}    ${run.alias}    ${run.digest}
    And Set To Dictionary    ${run.env}    GITHUB_RUN_ATTEMPT=2
    ${saved}=    When Run Candidate Writer
    Then Should Be Equal    ${saved}[mode]    verified-only
    And Should Be Equal    ${saved}[attempt]    2
    And Should Be Equal    ${saved}[qualification][attempt]    1
    And Should Contain    ${saved}[skip_reason]    Stable already has
    And Should Be Empty    ${run.writes}

A Manual Rehearsal Never Writes A Candidate Or A Publication Record
    ${run}=    Given A Qualified Beta
    And Set To Dictionary    ${run.env}    GITHUB_EVENT_NAME=workflow_dispatch    DRY_RUN=true
    And Set To Dictionary    ${run.tags}    ${run.alias}    ${run.digest}
    ${saved}=    When Run Candidate Writer    rehearse
    Then Should Be Equal    ${saved}    ${NONE}
    And Should Contain    ${run.summary}    dry run
    And Should Be Empty    ${run.writes}

Only A Publishing Run On Canonical Main Can Update Candidate
    FOR    ${field}    ${value}    IN
    ...    GITHUB_EVENT_NAME      pull_request
    ...    GITHUB_REF             refs/heads/other
    ...    GITHUB_REPOSITORY      other/ceph-containers
    ...    GITHUB_WORKFLOW_REF    another.yaml
    ...    DRY_RUN                true
        ${run}=    Given A Qualified Beta
        And Set To Dictionary    ${run.env}    ${field}    ${value}
        When Run Keyword And Expect Error    *publishing run on canonical main*    Run Candidate Writer
        Then Should Be Empty    ${run.writes}
    END

Another Run Or An Invalid Qualification Artifact Cannot Authorize Publication
    FOR    ${field}    ${value}    ${reason}    IN
    ...    id              56                         inconsistent artifact
    ...    name            squid-candidate-456-1      inconsistent artifact
    ...    name            tentacle-candidate-456-2   inconsistent artifact
    ...    expired         ${True}                    inconsistent artifact
    ...    digest          sha256:0000000000000000000000000000000000000000000000000000000000000000    checksum mismatch
        ${run}=    Given A Qualified Beta
        And Set To Dictionary    ${run.metadata}    ${field}    ${value}
        When Run Keyword And Expect Error    *${reason}*    Run Candidate Writer
        Then Should Be Empty    ${run.writes}
    END

Replayed Reports From A Different Run Or Commit Leave Candidate Unchanged
    FOR    ${field}    ${value}    IN
    ...    id          ${455}
    ...    head_sha    aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa
        ${run}=    Given A Qualified Beta
        And Set To Dictionary    ${run.metadata}[workflow_run]    ${field}    ${value}
        When Run Keyword And Expect Error    *inconsistent artifact*    Run Candidate Writer
        Then Should Be Empty    ${run.writes}
    END

A Qualification From A Future Attempt Is Rejected
    ${run}=    Given A Qualified Beta
    When Run Keyword And Expect Error    *invalid Candidate run*    Run Candidate Writer    attempt=2
    Then Should Be Empty    ${run.writes}

Changed Beta Or Stable Inputs Stop The Writer Even On A Retry
    FOR    ${field}    ${value}    ${reason}    IN
    ...    beta       moved          current Beta tags
    ...    stable     20.2.3         Stable baseline changed
    ...    expired    33             inconsistent artifact
        ${run}=    Given A Qualified Beta
        And Set To Dictionary    ${run.tags}    ${run.alias}    ${run.digest}
        And Change A Publication Input    ${field}    ${value}
        When Run Keyword And Expect Error    *${reason}*    Run Candidate Writer
        Then Should Be Empty    ${run.writes}
    END

A Passing Summary Cannot Replace A Missing Robot Report
    ${run}=    Given A Qualified Beta
    And Remove From Dictionary    ${run.reports}    rook
    When Run Keyword And Expect Error    *rook/output.xml*    Run Candidate Writer
    Then Should Be Empty    ${run.writes}

Cephadm Needs Its Own Passing Test And Suite
    FOR    ${tag}    ${test}    ${suite}    IN
    ...    rook       PASS    PASS
    ...    cephadm    FAIL    PASS
    ...    cephadm    PASS    FAIL
        ${run}=    Given A Qualified Beta
        And Set Client Report    cephadm    ${tag}    ${test}    ${suite}
        When Run Keyword And Expect Error    *passing cephadm Robot result*    Run Candidate Writer
        Then Should Be Empty    ${run.writes}
    END

A Failed Qualification Cannot Publish Despite Complete Samples
    ${run}=    Given A Qualified Beta
    And Set To Dictionary    ${run.record}    passed=${False}
    When Run Keyword And Expect Error    *inconsistent Candidate results*    Run Candidate Writer
    Then Should Be Empty    ${run.writes}

Short Soaks Cannot Publish Candidate
    FOR    ${client}    IN    rook    cephadm
        ${run}=    Given A Qualified Beta
        And Remove From List    ${run.samples}[${client}]    -1
        When Run Keyword And Expect Error    *expected 37 samples*    Run Candidate Writer
        Then Should Be Empty    ${run.writes}
    END

The Upgrade Must Lead Into The Same Cephadm Soak On The Exact Images
    FOR    ${index}    ${field}    ${value}    ${reason}    IN
    ...    0    source      wrong           Unexpected source
    ...    0    digest      wrong           Unexpected digest
    ...    1    fsid        new-cluster     lost the upgraded cluster
    ...    1    baseline    new-probe       lost the upgraded cluster
    ...    2    time        ${1}            unordered timestamp
    ...    3    digest      wrong           Unexpected digest
    ...    4    health      HEALTH_WARN     Unexpected health
    ...    5    cycles      ${0}            Unexpected cycles
        ${run}=    Given A Qualified Beta    stable=20.2.3
        And Set To Dictionary    ${run.samples}[cephadm][${index}]    ${field}    ${value}
        When Run Keyword And Expect Error    *${reason}*    Run Candidate Writer
        Then Should Be Empty    ${run.writes}
    END

A Failed Candidate Readback Cannot Produce A Verified Publication
    ${run}=    Given A Qualified Beta
    And Candidate Readback Differs
    When Run Keyword And Expect Error    *Candidate verification failed*    Run Candidate Writer
    Then Should Be True    $run.writes == [$run.alias]
