// Package proxy implements the transparent reverse proxy in front of an MCP server.
//
// Design: the gateway does NOT implement the MCP protocol. It forwards HTTP as-is
// (including SSE streams, session headers, and any protocol revision) and lets
// middleware inspect and decide. That keeps it compatible across spec revisions.
package proxy

import (
	"context"
	"errors"
	"io"
	"log/slog"
	"net"
	"net/http"
	"net/http/httputil"
	"net/url"
	"time"

	"github.com/ATLAS-B28/mcp-gateway/internal/middleware"
)

// New returns a handler that forwards every request to upstream.
// upstream should be a base URL (scheme + host, optional base path).
func New(upstream *url.URL, log *slog.Logger, modify func(*http.Response) error) http.Handler {
	return &httputil.ReverseProxy{
		Rewrite: func(pr *httputil.ProxyRequest) {
			pr.SetURL(upstream) // scheme, host, and path joined onto the upstream base
			pr.SetXForwarded()  // X-Forwarded-For/Host/Proto for the upstream's logs
			pr.Out.Header.Del("Accept-Encoding")
		},
		// Negative value = flush after every write. Required so SSE events reach
		// the client immediately instead of sitting in a buffer.
		ModifyResponse: modify,
		FlushInterval:  -1,
		Transport:      newTransport(),
		ErrorHandler: func(w http.ResponseWriter, r *http.Request, err error) {
			id := middleware.RequestIDFrom(r.Context())
			if errors.Is(err, context.Canceled) {
				// The client went away. Nothing to answer; not an error worth alarming on.
				log.Debug("client canceled", slog.String("request_id", id))
				return
			}
			log.Error("upstream error", slog.String("request_id", id), slog.Any("err", err))
			w.Header().Set("Content-Type", "application/json")
			w.WriteHeader(http.StatusBadGateway)
			_, _ = io.WriteString(w, `{"error":"bad_gateway"}`)
		},
	}

}

// newTransport returns a transport with sane connection-level timeouts but NO
// overall request timeout, because MCP responses may legitimately stream for a long time.
func newTransport() *http.Transport {
	return &http.Transport{
		DialContext:           (&net.Dialer{Timeout: 5 * time.Second, KeepAlive: 30 * time.Second}).DialContext,
		TLSHandshakeTimeout:   5 * time.Second,
		ResponseHeaderTimeout: 30 * time.Second, // time to first byte of headers only
		MaxIdleConns:          100,
		MaxIdleConnsPerHost:   32,
		IdleConnTimeout:       90 * time.Second,
		ForceAttemptHTTP2:     true,
	}
}
