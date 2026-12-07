package auth

import (
	"context"
	"crypto/rand"
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"errors"
	"fmt"
	"net/http"
	"strings"

	"github.com/ATLAS-B28/mcp-gateway/internal/middleware"
	"github.com/ATLAS-B28/mcp-gateway/internal/rpc"
)

const keyPrefix = "bwk_"

func NewKey() (key, hash string, err error) {
	var b [32]byte
	if _, err := rand.Read(b[:]); err != nil {
		return "", "", err
	}
	key = keyPrefix + base64.RawURLEncoding.EncodeToString(b[:])
	return key, HashKey(key), nil
}

func HashKey(key string) string {
	sum := sha256.Sum256([]byte(key))
	return hex.EncodeToString(sum[:])
}

type Store struct {
	byHash map[[32]byte]string
}

func NewStore(enteries map[string]string) (*Store, error) {
	s := &Store{byHash: make(map[[32]byte]string, len(enteries))}
	for id, h := range enteries {
		if id == "" {
			return nil, errors.New("auth: empty client id")
		}
		raw, err := hex.DecodeString(h)
		if err != nil || len(raw) != sha256.Size {
			return nil, fmt.Errorf("auth: client %q: key hash must be 64 hex characters", id)
		}
		var d [32]byte
		copy(d[:], raw)

		if other, dup := s.byHash[d]; dup {
			return nil, fmt.Errorf("auth: clients %q and %q share the same key", other, id)
		}
		s.byHash[d] = id
	}
	return s, nil
}

func (s *Store) Authenticate(key string) (clientId string, ok bool) {
	id, ok := s.byHash[sha256.Sum256([]byte(key))]
	return id, ok
}

type clientKey struct{}

func ClientIDForm(ctx context.Context) string {
	id, _ := ctx.Value(clientKey{}).(string)
	return id
}

func Middleware(s *Store) func(http.Handler) http.Handler {
	return func(next http.Handler) http.Handler {
		return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
			meta := middleware.MetaForm(r.Context())
			token, ok := bearerToken(r)
			var id string
			if ok {
				id, ok = s.Authenticate(token)
			}
			if !ok {
				meta.Decision, meta.Reason = "unauthenticate", "missing or invalid credentials"
				w.Header().Set("WWW-Authenticate", `Bearer realm="bulwark"`)
				rpc.WriteError(w, http.StatusUnauthorized, nil, rpc.CodeInvalidRequest, "unauthorized")
				return
			}

			meta.Client = id
			r.Header.Del("Authorization")
			next.ServeHTTP(w, r.WithContext(context.WithValue(r.Context(), clientKey{}, id)))
		})
	}
}

func bearerToken(r *http.Request) (string, bool) {
	const scheme = "Bearer "
	h := r.Header.Get("Authorization")
	if len(h) <= len(scheme) || !strings.EqualFold(h[:len(scheme)], scheme) {
		return "", false
	}
	t := strings.TrimSpace(h[len(scheme):])
	return t, t != ""
}

func RateLimitKey(fallback func(*http.Request) string) func(*http.Request) string {
	return func(r *http.Request) string {
		if id := ClientIDForm(r.Context()); id != "" {
			return "client:" + id
		}
		return "ip:" + fallback(r)
	}
}
