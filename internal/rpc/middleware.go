package rpc

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"strings"
	"time"

	"github.com/ATLAS-B28/mcp-gateway/internal/middleware"
)

const (
	CodeParseError     = -32700
	CodeInvalidRequest = -32600
	CodePolicyDenied   = -32001
	CodeUnauthorized   = -32002
	CodeScanBlocked    = -32003
)

type callsKey struct{}

func CallsForm(ctx context.Context) []Call {
	c, _ := ctx.Value(callsKey{}).([]Call)
	return c
}

func ErrorBody(id json.RawMessage, code int, msg string) []byte {
	if len(id) == 0 {
		id = nil
	}
	type errBody struct {
		Code    int    `json:"code"`
		Message string `json:"message"`
	}
	body, _ := json.Marshal(struct {
		JSON  string          `json:"jsonrpc"`
		ID    json.RawMessage `json:"id"`
		Error errBody         `json:"error"`
	}{"2.0", id, errBody{code, msg}})
	return body
}

func WriteError(w http.ResponseWriter, status int, id json.RawMessage, code int, msg string) {
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(status)
	_, _ = w.Write(ErrorBody(id, code, msg))
}

func Middleware(maxBytes int64, readTimeout time.Duration) func(http.Handler) http.Handler {
	return func(next http.Handler) http.Handler {
		return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
			if r.Method != http.MethodPost {
				next.ServeHTTP(w, r)
				return
			}
			if enc := r.Header.Get("Content-Encoding"); enc != "" && !strings.EqualFold(enc, "identity") {
				WriteError(w, http.StatusUnsupportedMediaType, nil, CodeInvalidRequest, "content encoding not supported")
				return
			}
			rc := http.NewResponseController(w)
			_ = rc.SetReadDeadline(time.Now().Add(readTimeout))
			r.Body = http.MaxBytesReader(w, r.Body, maxBytes)
			body, err := io.ReadAll(r.Body)
			_ = rc.SetReadDeadline(time.Time{})
			if err != nil {
				var tooBig *http.MaxBytesError
				if errors.As(err, &tooBig) {
					WriteError(w, http.StatusRequestEntityTooLarge, nil, CodeParseError, "request body too large")
					return
				}
				WriteError(w, http.StatusBadRequest, nil, CodeParseError, "failed to read request body")
				return
			}
			calls, err := Parse(body)
			if err != nil {
				WriteError(w, http.StatusBadRequest, nil, CodeParseError, "Invalid JSON-RPC message")
				return
			}
			meta := middleware.MetaForm(r.Context())
			var methods, tools []string
			for _, c := range calls {
				methods = append(methods, c.Method)
				if c.Tool != "" {
					tools = append(tools, c.Tool)
				}
			}
			meta.RCPMethods = strings.Join(methods, ",")
			meta.Tools = strings.Join(tools, ",")

			r.Body = io.NopCloser(bytes.NewReader(body))
			next.ServeHTTP(w, r.WithContext(context.WithValue(r.Context(), callsKey{}, calls)))
		})

	}
}
