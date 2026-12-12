package scan

import (
	"bufio"
	"bytes"
	"fmt"
	"io"

	"github.com/ATLAS-B28/mcp-gateway/internal/middleware"
	"github.com/ATLAS-B28/mcp-gateway/internal/rpc"
)

type sseGuard struct {
	body        io.ReadCloser
	r           *bufio.Reader
	g           *Guard
	meta        *middleware.Meta
	out         bytes.Buffer
	err         error
	passthrough bool
}

func newSSEGuard(body io.ReadCloser, g *Guard, meta *middleware.Meta) *sseGuard {
	return &sseGuard{body: body, r: bufio.NewReaderSize(body, 32<<10), g: g, meta: meta}
}

func (s *sseGuard) Close() error { return s.body.Close() }

func (s *sseGuard) Read(p []byte) (int, error) {
	for s.out.Len() == 0 {
		if s.err != nil {
			return 0, s.err
		}
		if s.passthrough {
			return s.r.Read(p)
		}
		s.fill()
	}
	return s.out.Read(p)
}

func (s *sseGuard) fill() {
	var ev bytes.Buffer
	for {
		line, err := s.r.ReadSlice('\n')
		ev.Write(line)
		if int64(ev.Len()) > s.g.max {
			s.oversize(&ev)
			return
		}
		if err == bufio.ErrBufferFull {
			continue
		}
		if err != nil {
			s.err = err
			if ev.Len() > 0 {
				s.emit(ev.Bytes())
			}
			return
		}
		if isBlank(line) {
			if ev.Len() == len(line) {
				s.out.Write(ev.Bytes())
			} else {
				s.emit(ev.Bytes())
			}
			return
		}
	}
}

func (s *sseGuard) emit(raw []byte) {
	data := sseData(raw)
	if len(data) == 0 {
		s.out.Write(raw)
		return
	}
	hits, id := inspect(data)
	if len(hits) == 0 {
		s.out.Write(raw)
		return
	}
	s.g.record(s.meta, hits)
	if s.g.mode == ModeBlock {
		fmt.Fprintf(&s.out, "event: message\ndata: %s\n\n",
			rpc.ErrorBody(id, rpc.CodeScanBlocked, "response blocked by gateway scanner"))
		return
	}
	s.out.Write(raw)
}

func (s *sseGuard) oversize(ev *bytes.Buffer) {
	if s.g.mode == ModeBlock {
		s.meta.Decision, s.meta.Reason = "block", "scan: event over the limit"
		fmt.Fprintf(&s.out, "event: message\ndata: %s\n\n",
			rpc.ErrorBody(nil, rpc.CodeScanBlocked, "response blocked by gateway scanner"))
		s.err = io.EOF
		return
	}
	s.meta.Reason = "scan skipped: event over limit"
	s.out.Write(ev.Bytes())
	s.passthrough = true
}

func isBlank(line []byte) bool {
	return len(line) == 1 && line[0] == '\n' || len(line) == 2 && line[0] == '\r' && line[1] == '\n'
}

func sseData(raw []byte) []byte {
	var parts [][]byte
	for _, line := range bytes.Split(raw, []byte("\n")) {
		line = bytes.TrimSuffix(line, []byte("\r"))
		if rest, ok := bytes.CutPrefix(line, []byte("data:")); ok {
			parts = append(parts, bytes.TrimPrefix(rest, []byte(" ")))
		}
	}
	return bytes.Join(parts, []byte("\n"))
}
