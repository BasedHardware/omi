package main

import "testing"

func runtimeProblems(t *testing.T, files map[string]string) []string {
	t.Helper()
	tr, err := load(write(t, files))
	if err != nil {
		t.Fatal(err)
	}
	return checkRuntime(tr)
}

func TestResponseClosePreservesSuccess(t *testing.T) {
	t.Parallel()
	const src = `package client
func read(){
    body, err := io.ReadAll(resp.Body)
    if late := resp.Body.Close(); err == nil && late != nil { err = late }
    fault = c.read(resp, out)
    if err := resp.Body.Close(); err != nil && fault == nil { return &Fault{Kind: FaultTransport} }
    text, err := c.read(resp)
    if late := resp.Body.Close(); late != nil && err == nil { return "", classify(CauseTransient) }
    text, err = c.read(resp)
    if late := resp.Body.Close(); late != nil && err == nil { return text, nil }
    body, err = io.ReadAll(resp.Body)
    if late := resp.Body.Close(); late != nil && err != nil { err = errors.Join(err, late) }
    body, err = io.ReadAll(file)
    if late := file.Close(); late != nil && err == nil { err = late }
}`
	got := runtimeProblems(t, map[string]string{"read.go": src, "read_test.go": src})
	for _, line := range []string{"4", "6", "8"} {
		expect(t, got, "read.go:"+line+":", "Body.Close")
	}
	if len(got) != 3 {
		t.Fatal(got)
	}
}

func TestSessionJoinPlans(t *testing.T) {
	t.Parallel()
	const bad = "package store\nconst q = `FROM session_chunks c JOIN queue_tenants t USING (a, uid)`"
	got := runtimeProblems(t, map[string]string{
		"internal/adapters/sessionstore/allowance.go":     bad,
		"internal/adapters/sessionprivacy/publication.go": "package privacy\nconst q = `FROM candidates s JOIN queue_tenants q ON q.uid=s.uid`",
		"internal/adapters/sessionprivacy/purge.go":       "package privacy\nconst q = `FROM session_chunks c LEFT JOIN sessions s USING(uid,session_id) WHERE (s.`+matchesPurge+`) OR (c.uid=$1)`",
		"internal/queue/plans.go":                         "package queue\nconst q = `FROM sessions AS s join queue_tenants AS t on s.uid = t.uid`",
		"internal/queue/safe.go": "package queue\nconst a = `FROM jobs j JOIN queue_tenants USING(uid)`\n" +
			"const b = `FROM sessions s JOIN queue_tenants q ON q.uid=s.uid COLLATE \"default\"`\n" +
			"const c = `FROM sessions s LEFT JOIN session_chunks c ON c.uid=s.uid WHERE s.uid=$1 AND (c.x OR c.y)`\n" +
			"const d = `FROM sessions s LEFT JOIN session_chunks c ON c.uid=s.uid WHERE s.x OR s.y`",
		"internal/queue/ignored_test.go": bad,
		"internal/elsewhere/ignored.go":  bad,
	})
	for _, file := range []string{"allowance", "publication", "plans"} {
		expect(t, got, file+".go", "COLLATE")
	}
	expect(t, got, "purge.go", "LEFT JOIN")
	if len(got) != 4 {
		t.Fatal(got)
	}
}

func TestPrePairingVisibility(t *testing.T) {
	t.Parallel()
	const root = "internal/adapters/conversationviews/"
	got := runtimeProblems(t, map[string]string{
		root + "readmodel/rowvisible/rowvisible.go": `package rowvisible
func Visible(){ if len(fields)==0 {return} }
func ScoutHidden(){ return fields["deleted"] }`,
		root + "readmodel/detailread/detailread.go":     "package detailread; func Resolve(){return deleted}",
		root + "readmodel/homemode/homemode.go":         "package homemode; func Resolve(){return mode}",
		root + "readmodel/pagefill/pagefill.go":         "package pagefill; func Scout(){return func(){return readmodel.Quarantined(f)}}",
		root + "folders.go":                             "package views; func visibleCandidate(){return deleted}",
		"internal/playback/snapshot.go":                 "package playback; func Active(){return deleted}; func Resolve(){return Active(d)}",
		"internal/adapters/playbackworker/authority.go": "package playbackworker; func readRow(){return d}",
	})
	for _, name := range []string{"Visible", "ScoutHidden", "Resolve", "visibleCandidate", "Active", "readRow"} {
		expect(t, got, name+" must check Quarantined")
	}
	if len(got) != 6 {
		t.Fatal(got)
	}
}

func TestShutdownOrder(t *testing.T) {
	t.Parallel()
	got := runtimeProblems(t, map[string]string{
		"internal/platform/apix/server.go": `package apix
func (s *Server) ready(){ if s.draining.Load(){return}; p.ask(ctx); w.WriteHeader(http.StatusOK) }
func (s *Server) shutdown(){api.Shutdown(grace); last,end:=context.WithTimeout(context.WithoutCancel(ctx), timeout); ops.Shutdown(last)}`,
		"cmd/workerd/http.go": `package main
func serve(){ go func(){workers.Stop(); maintenanceGroup.Wait(); store.Close()}(); stopServers(ctx) }`,
	})
	expect(t, got, "server.go:2", "draining.Load")
	expect(t, got, "server.go:3", "grace")
	expect(t, got, "http.go", "store.Close")
	if len(got) != 3 {
		t.Fatal(got)
	}
	safe := runtimeProblems(t, map[string]string{
		"internal/platform/apix/server.go": `package apix
func (s *Server) ready(){p.ask(ctx); if s.draining.Load(){return}; w.WriteHeader(200)}
func (s *Server) shutdown(){api.Shutdown(grace); last,end:=context.WithTimeout(grace, timeout); ops.Shutdown(last)}`,
		"cmd/workerd/http.go": `package main
func serve(){ g.Go(func(){server.Shutdown(ctx)}); go func(){g.Wait(); store.Close()}() }`,
	})
	if len(safe) != 0 {
		t.Fatal(safe)
	}
}
