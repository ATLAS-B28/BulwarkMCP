package middleware

import (
	"log/slog"
	"net/http"
	"time"
)

// Logging emits one structured log line per request.
func Logging(log *slog.Logger) Middleware {
	return func(next http.Handler) http.Handler {
		return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
			start := time.Now()
			ctx, meta := withMeta(r.Context())
			r = r.WithContext(ctx)
			rec := &statusRecorder{ResponseWriter: w, status: http.StatusOK}
			next.ServeHTTP(rec, r)
			attrs := []slog.Attr{
				slog.String("request_id", RequestIDFrom(r.Context())),
				slog.String("method", r.Method),
				slog.String("path", r.URL.Path),
				slog.Int("status", rec.status),
				slog.Int64("bytes", rec.bytes),
				slog.Float64("duration_ms", float64(time.Since(start).Microseconds())/1000),
				slog.String("remote", r.RemoteAddr),
			}

			if meta.Client != "" {
				attrs = append(attrs, slog.String("client", meta.Client))
			}

			if meta.RCPMethods != "" {
				attrs = append(attrs, slog.String("rpc_method", meta.RCPMethods))
			}
			if meta.Tools != "" {
				attrs = append(attrs, slog.String("tool", meta.Tools))
			}
			if meta.Reason != "" {
				attrs = append(attrs, slog.String("reason", meta.Reason))
			}
			decision := meta.Decision
			if decision == "" {
				if rec.status < 400 {
					decision = "allow"
				} else {
					decision = "error" // e.g. a 502 because the upstream was down
				}
			}
			attrs = append(attrs, slog.String("decision", decision))
			log.LogAttrs(r.Context(), slog.LevelInfo, "request", attrs...)
		})
	}
}

// statusRecorder captures status and size while staying transparent to
// streaming: it exposes Flush and Unwrap so SSE responses are not buffered.
type statusRecorder struct {
	http.ResponseWriter
	status int
	bytes  int64
	wrote  bool
}

func (s *statusRecorder) WriteHeader(code int) {
	if !s.wrote {
		s.status, s.wrote = code, true
	}
	s.ResponseWriter.WriteHeader(code)
}

func (s *statusRecorder) Write(b []byte) (int, error) {
	s.wrote = true
	n, err := s.ResponseWriter.Write(b)
	s.bytes += int64(n)
	return n, err
}

// Flush lets http.Flusher type assertions (and httputil.ReverseProxy) work.
func (s *statusRecorder) Flush() {
	s.wrote = true
	_ = http.NewResponseController(s.ResponseWriter).Flush()
}

// Unwrap lets http.NewResponseController reach the underlying writer.
func (s *statusRecorder) Unwrap() http.ResponseWriter { return s.ResponseWriter }
