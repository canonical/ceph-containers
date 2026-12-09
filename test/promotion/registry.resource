*** Settings ***
Library     OperatingSystem
Library     Process
Library     String
Library     Collections

*** Variables ***
@{UNRELATED_RELEASE_TAGS}    latest    tentacle-edge    tentacle-beta    squid-candidate    squid-stable    squid    dev-edge

*** Keywords ***
Start Disposable Registry
    ${tmp}=    Evaluate    tempfile.mkdtemp(prefix='squid-registry-')    modules=tempfile
    Set Suite Variable    ${TMP}    ${tmp}
    Start Process    crane    registry    serve    --address    127.0.0.1:0    alias=fixture    stderr=${TMP}/registry.log
    ${host}=    Wait Until Keyword Succeeds    5s    100ms    Read Listening Address
    Set Suite Variable    ${HOST}    ${host}

Read Listening Address
    ${log}=    Get File    ${TMP}/registry.log
    ${ports}=    Get Regexp Matches    ${log}    serving on port ([0-9]+)    1
    Should Not Be Empty    ${ports}
    RETURN    127.0.0.1:${ports}[0]

Stop Disposable Registry
    Terminate Process    fixture    kill=True
    Remove Directory    ${TMP}    recursive=True

Stage Two Revisions
    ${id}=    Evaluate    uuid.uuid4().hex    modules=uuid
    Set Test Variable    ${REPO}    ${HOST}/squid/${id}
    Set Test Variable    ${REV_A}    19.2.3-amd64-20261204T000000000Z
    Set Test Variable    ${REV_B}    19.2.3-amd64-20261204T060000000Z
    FOR    ${tag}    IN    ${REV_A}    ${REV_B}
        Create File    ${TMP}/revision    ${tag}
        Run Checked    tar    -cf    ${TMP}/layer.tar    -C    ${TMP}    revision
        Run Checked    crane    append    --oci-empty-base    -f    ${TMP}/layer.tar    -t    ${REPO}:${tag}
        Run Checked    crane    mutate    ${REPO}:${tag}    --set-platform    linux/amd64
        ...    -l    ceph=True    -l    org.opencontainers.image.version=19.2.3    -t    ${REPO}:${tag}
    END
    ${a}=    Resolve Tag    ${REV_A}
    ${b}=    Resolve Tag    ${REV_B}
    Should Not Be Equal    ${a}    ${b}
    Set Test Variable    ${A}    ${a}
    Set Test Variable    ${B}    ${b}
    FOR    ${tag}    IN    @{UNRELATED_RELEASE_TAGS}
        Publish Tested Digest    ${B}    ${tag}
    END

Resolve Tag
    [Arguments]    ${tag}
    ${digest}=    Run Checked    crane    digest    ${REPO}:${tag}
    Should Match Regexp    ${digest}    ^sha256:[a-f0-9]{64}$
    RETURN    ${digest}

Tag Should Resolve To
    [Arguments]    ${tag}    ${expected}
    ${observed}=    Resolve Tag    ${tag}
    Should Be Equal    ${observed}    ${expected}    msg=Unexpected digest for ${tag}

Run Checked
    [Arguments]    @{command}
    ${result}=    Run Process    @{command}    timeout=20s    on_timeout=kill
    Should Be Equal As Integers    ${result.rc}    0    ${result.stderr}
    RETURN    ${result.stdout}

Publish Tested Digest
    [Arguments]    ${digest}    ${tag}
    Run Checked    crane    tag    ${REPO}@${digest}    ${tag}
