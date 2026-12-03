.PHONY: build run test vet fmt bench
build:
	CGO_ENABLED=0 go build -o bin/gateway ./cmd/gateway
run:
	GATEWAY_UPSTREAM=$${GATEWAY_UPSTREAM:-http://localhost:3001} go run ./cmd/gateway
test:
	go test -race -count=1 ./...
vet:
	go vet ./...
fmt:
	gofmt -l -w .
bench:
	go test -run=^$$ -bench=. -benchmem ./...
