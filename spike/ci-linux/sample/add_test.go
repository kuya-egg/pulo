package sample

import (
	"database/sql"
	"os"
	"runtime"
	"testing"

	_ "github.com/lib/pq"
)

func TestAdd(t *testing.T) {
	t.Log("runs as", runtime.GOARCH)
	if Add(1, 2) != 3 {
		t.Fatal("1 + 2")
	}
}

func TestDatabase(t *testing.T) {
	url := os.Getenv("DATABASE_URL")
	if url == "" {
		t.Skip("no DATABASE_URL")
	}
	db, err := sql.Open("postgres", url)
	if err != nil {
		t.Fatal(err)
	}
	var n int
	if err := db.QueryRow("select 6 * 7").Scan(&n); err != nil || n != 42 {
		t.Fatal(n, err)
	}
}
