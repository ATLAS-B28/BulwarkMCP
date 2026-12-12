package proxy

import (
	"bufio"
	"context"
	"fmt"
	"io"
	"log/slog"
	"net/http"
	"net/http/httptest"
	"net/url"
	"strings"
	"testing"
	"time"

	"github.com/ATLAS-B28/mcp-gateway/internal/middleware"
)

func quietLog() *slog.Logger { return slog.New(slog.NewTextHandler(io.Discard, nil)) }

// gateway builds the same chain main() uses, in front of an upstream URL.
func gateway(t *testing.T, upstream string) *httptest.Server {
	t.Helper()
	u, err := url.Parse(upstream)
	if err != nil {
		t.Fatal(err)
	}
	log := quietLog()
	h := middleware.Chain(New(u, log, nil),
		middleware.RequestID, middleware.Logging(log), middleware.Recover(log))
	gw := httptest.NewServer(h)
	t.Cleanup(gw.Close)
	return gw
}

func TestForwardsRequest(t *testing.T) {
	up := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		body, _ := io.ReadAll(r.Body)
		w.Header().Set("X-Seen-Method", r.Method)
		w.Header().Set("X-Seen-URI", r.URL.RequestURI())
		w.Header().Set("X-Seen-Request-ID", r.Header.Get("X-Request-ID"))
		w.Header().Set("X-Seen-XFF", r.Header.Get("X-Forwarded-For"))
		w.WriteHeader(http.StatusAccepted)
		_, _ = w.Write(body)
	}))
	defer up.Close()
	gw := gateway(t, up.URL)

	resp, err := http.Post(gw.URL+"/mcp?x=1", "application/json", strings.NewReader(`{"jsonrpc":"2.0"}`))
	if err != nil {
		t.Fatal(err)
	}
	defer resp.Body.Close()
	got, _ := io.ReadAll(resp.Body)

	if resp.StatusCode != http.StatusAccepted || string(got) != `{"jsonrpc":"2.0"}` {
		t.Fatalf("status=%d body=%q", resp.StatusCode, got)
	}
	if resp.Header.Get("X-Seen-Method") != "POST" || resp.Header.Get("X-Seen-URI") != "/mcp?x=1" {
		t.Fatalf("method/uri not forwarded: %v", resp.Header)
	}
	if id := resp.Header.Get("X-Seen-Request-ID"); id == "" || id != resp.Header.Get("X-Request-ID") {
		t.Fatalf("request id not forwarded upstream: %q vs %q", id, resp.Header.Get("X-Request-ID"))
	}
	if resp.Header.Get("X-Seen-XFF") == "" {
		t.Fatal("X-Forwarded-For missing")
	}
}

// Proves SSE is not buffered: the first event must arrive while the upstream
// is still holding the stream open.
func TestStreamingIsNotBuffered(t *testing.T) {
	release := make(chan struct{})
	up := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "text/event-stream")
		fmt.Fprint(w, "data: one\n\n")
		w.(http.Flusher).Flush()
		<-release
		fmt.Fprint(w, "data: two\n\n")
	}))
	defer up.Close()
	defer func() {
		select {
		case <-release:
		default:
			close(release)
		}
	}()
	gw := gateway(t, up.URL)

	ctx, cancel := context.WithTimeout(context.Background(), 3*time.Second)
	defer cancel()
	req, _ := http.NewRequestWithContext(ctx, "GET", gw.URL, nil)
	resp, err := http.DefaultClient.Do(req)
	if err != nil {
		t.Fatalf("no response headers while upstream held stream open: %v", err)
	}
	defer resp.Body.Close()

	br := bufio.NewReader(resp.Body)
	line, err := br.ReadString('\n')
	if err != nil || line != "data: one\n" {
		t.Fatalf("first event not delivered promptly: %q err=%v", line, err)
	}

	close(release)
	rest, _ := io.ReadAll(br)
	if !strings.Contains(string(rest), "data: two") {
		t.Fatalf("second event missing: %q", rest)
	}
}

// Proves a client disconnect cancels the upstream request (no leaked work).
func TestClientCancelPropagatesUpstream(t *testing.T) {
	upstreamSawCancel := make(chan struct{})
	up := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.WriteHeader(http.StatusOK)
		w.(http.Flusher).Flush()
		<-r.Context().Done()
		close(upstreamSawCancel)
	}))
	defer up.Close()
	gw := gateway(t, up.URL)

	ctx, cancel := context.WithCancel(context.Background())
	req, _ := http.NewRequestWithContext(ctx, "GET", gw.URL, nil)
	resp, err := http.DefaultClient.Do(req)
	if err != nil {
		t.Fatal(err)
	}
	cancel()
	resp.Body.Close()

	select {
	case <-upstreamSawCancel:
	case <-time.After(3 * time.Second):
		t.Fatal("upstream request was not canceled after client disconnect")
	}
}

func TestUpstreamDownReturns502(t *testing.T) {
	up := httptest.NewServer(http.NotFoundHandler())
	addr := up.URL
	up.Close() // nothing listening anymore
	gw := gateway(t, addr)

	resp, err := http.Get(gw.URL)
	if err != nil {
		t.Fatal(err)
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusBadGateway {
		t.Fatalf("status = %d, want 502", resp.StatusCode)
	}
}
