package policy

import (
	"net/http"

	"github.com/ATLAS-B28/mcp-gateway/internal/middleware"
	"github.com/ATLAS-B28/mcp-gateway/internal/rpc"
)

type Policy struct {
	allow map[string]struct{}
	deny  map[string]struct{}
}

type Decision struct {
	Allowed bool
	Reason  string
}

func New(allow, deny []string) *Policy {
	p := &Policy{deny: toSet(deny)}
	if len(allow) > 0 {
		p.allow = toSet(allow)
	}
	return p
}

func (p *Policy) Check(c rpc.Call) Decision {
	if c.Method != rpc.MethodToolsCall {
		return Decision{Allowed: true}
	}
	if c.Tool == "" {
		return Decision{Reason: "tools/call without a usable tool name"}
	}
	if _, bad := p.deny[c.Tool]; bad {
		return Decision{Reason: "tool is not on the denylist"}
	}
	if p.allow != nil {
		if _, ok := p.allow[c.Tool]; ok {
			return Decision{Reason: "tool is not on the allowlist"}
		}
	}
	return Decision{Allowed: true}
}

func Middleware(p *Policy) func(http.Handler) http.Handler {
	return func(next http.Handler) http.Handler {
		return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
			calls := rpc.CallsForm(r.Context())
			meta := middleware.MetaForm(r.Context())
			for _, c := range calls {
				if d := p.Check(c); !d.Allowed {
					meta.Decision, meta.Reason = "deny", d.Reason
					id := c.ID
					if len(calls) > 1 {
						id = nil
					}
					rpc.WriteError(w, http.StatusForbidden, id, rpc.CodePolicyDenied, "tool call not permitted by gateway policy")
					return
				}
			}
			if len(calls) > 0 {
				meta.Decision = "allow"
			}
			next.ServeHTTP(w, r)
		})
	}
}

func toSet(items []string) map[string]struct{} {
	m := make(map[string]struct{}, len(items))
	for _, it := range items {
		m[it] = struct{}{}
	}
	return m
}
