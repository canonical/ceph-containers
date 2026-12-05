*** Settings ***
Library     OperatingSystem
Library     Process
Library     String

*** Keywords ***
Start Disposable Registry
    ${tmp}=    Evaluate    tempfile.mkdtemp(prefix='tentacle-registry-')    modules=tempfile
    Set Suite Variable    ${TMP}    ${tmp}
    Start Process    registry    -port    0    alias=fixture    stderr=${TMP}/registry.log
    ${port}=    Wait Until Keyword Succeeds    5s    100ms    Read Listening Port
    Set Suite Variable    ${HOST}    localhost:${port}

Read Listening Port
    ${log}=    Get File    ${TMP}/registry.log
    ${ports}=    Get Regexp Matches    ${log}    serving on port ([0-9]+)    1
    Should Not Be Empty    ${ports}
    RETURN    ${ports}[0]

Stop Disposable Registry
    Terminate All Processes    kill=True
    Remove Directory    ${TMP}    recursive=True

Stage Two Revisions
    ${id}=    Evaluate    uuid.uuid4().hex    modules=uuid
    Set Test Variable    ${REPO}    ${HOST}/tentacle/${id}
    FOR    ${tag}    IN    rev-a    rev-b
        Create File    ${TMP}/revision    ${tag}
        Run Checked    tar    -cf    ${TMP}/layer.tar    -C    ${TMP}    revision
        Run Checked    crane    append    --oci-empty-base    -f    ${TMP}/layer.tar    -t    ${REPO}:${tag}
    END
    ${a}=    Resolve Tag    rev-a
    ${b}=    Resolve Tag    rev-b
    Should Not Be Equal    ${a}    ${b}
    Set Test Variable    ${A}    ${a}
    Set Test Variable    ${B}    ${b}

Resolve Tag
    [Arguments]    ${tag}
    ${digest}=    Run Checked    crane    digest    ${REPO}:${tag}
    Should Match Regexp    ${digest}    ^sha256:[a-f0-9]{64}$
    RETURN    ${digest}

Run Checked
    [Arguments]    @{command}
    ${result}=    Run Process    @{command}    timeout=20s    on_timeout=kill
    Should Be Equal As Integers    ${result.rc}    0    ${result.stderr}
    RETURN    ${result.stdout}

Publish Tested Digest
    [Arguments]    ${digest}    ${tag}
    Run Checked    crane    tag    ${REPO}@${digest}    ${tag}
