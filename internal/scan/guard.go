package scan

import (
	"bytes"
	"fmt"
	"io"
	"mime"
	"net/http"
	"strconv"
	"strings"

	"github.com/ATLAS-B28/mcp-gateway/internal/middleware"
	"github.com/ATLAS-B28/mcp-gateway/internal/rpc"
)

type Mode string

const (
	ModeOff   Mode = "off"
	ModeFlag  Mode = "flag"
	ModeBlock Mode = "block"
)

func ParseMode(s string) (Mode, error) {
	switch m := Mode(strings.ToLower(strings.TrimSpace(s))); m {
	case ModeOff, ModeFlag, ModeBlock:
		return m, nil
	case "":
		return ModeFlag, nil
	}
	return "", fmt.Errorf("scan mode must be off, flag or block, got %q", s)
}

type Guard struct {
	mode Mode
	max  int64
}

func NewGuard(mode Mode, maxBytes int64) *Guard {
	return &Guard{mode: mode, max: maxBytes}
}

func (g *Guard) Hook(resp *http.Response) error {
	if g.mode == ModeOff || resp.Body == nil {
		return nil
	}
	meta := &middleware.Meta{}
	if resp.Request != nil {
		meta = middleware.MetaForm(resp.Request.Context())
	}
	ct, _, _ := mime.ParseMediaType(resp.Header.Get("Content-Type"))
	switch ct {
	case "application/json":
		return g.scanJson(resp, meta)
	case "text/event-stream":
		resp.Body = newSSEGuard(resp.Body, g, meta)
	}
	return nil
}

func (g *Guard) scanJson(resp *http.Response, meta *middleware.Meta) error {
	if enc := resp.Header.Get("Content-Encoding"); enc != "" && !strings.EqualFold(enc, "identity") {
		return g.skipOrdBlock(resp, meta, "encoded response cannot be scanned", nil)
	}

	body, err := io.ReadAll(io.LimitReader(resp.Body, g.max+1))
	if err != nil {
		resp.Body.Close()
		return err
	}
	if int64(len(body)) > g.max {
		rest := resp.Body
		if g.mode == ModeBlock {
			rest.Close()
			return g.skipOrdBlock(resp, meta, "response over scan limit", nil)
		}
		meta.Reason = "scan skipped: response over limit"
		resp.Body = &joined{
			Reader: io.MultiReader(bytes.NewBuffer(body), rest),
			Closer: rest,
		}
		return nil
	}
	resp.Body.Close()
	hits, id := inspect(body)
	if len(hits) == 0 {
		resp.Body = io.NopCloser(bytes.NewReader(body))
		return nil
	}
	g.record(meta, hits)
	if g.mode == ModeBlock {
		replace(resp, rpc.ErrorBody(id, rpc.CodeScanBlocked, "response blocked by gateway scanner"))
		return nil
	}
	resp.Body = io.NopCloser(bytes.NewReader(body))
	return nil

}

func (g *Guard) skipOrdBlock(resp *http.Response, meta *middleware.Meta, why string, id []byte) error {
	if g.mode == ModeBlock {
		meta.Decision, meta.Reason = "block", "scan: "+why
		replace(resp, rpc.ErrorBody(id, rpc.CodeScanBlocked, "response blocked by gateway scanner"))
		return nil
	}
	meta.Reason = "scan skipped: " + why
	return nil

}

func (g *Guard) record(meta *middleware.Meta, hits []string) {
	meta.Decision = "flag"
	if g.mode == ModeBlock {
		meta.Decision = "block"
	}
	meta.Reason = "scan: " + strings.Join(hits, ",")
}

func replace(resp *http.Response, body []byte) {
	resp.Body = io.NopCloser(bytes.NewReader(body))
	resp.ContentLength = int64(len(body))
	resp.Header.Set("Content-Length", strconv.Itoa(len(body)))
	resp.Header.Set("Content-Type", "application/json")
	resp.Header.Del("Content-Encoding")
}

type joined struct {
	io.Reader
	io.Closer
}
