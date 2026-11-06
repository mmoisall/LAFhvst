/* 페어링 링크 파서 테스트 (frontend/js/pairing.js).
 *
 * 실행: node tests/pairing_link.test.js
 */

const path = require("path");

const { parse } = require(path.resolve(__dirname, "..", "frontend", "js", "pairing.js"));

const failures = [];
let passed = 0;

function ok(condition, message) {
  if (condition) {
    passed += 1;
    console.log("PASS " + message);
  } else {
    failures.push(message);
    console.log("FAIL " + message);
  }
}

const TOKEN = "IEMVil1LdfsRwg-kanmr7he7WpkE5iy4WV0K-a14Zk4";
const APP_KEY = "MFkwEwYHKoZIzj0CAQYIKoZIzj0DAQcDQgAEpzGVLZp0itqeIo8Bzvv09EHkdzgOsWz7hK2v4jwc9_7f9xvZkmFhN4it1xaM8BQ4X7WAvJUgzc8orJGqvnwM5A";

// 1) 데스크톱이 보여주는 프래그먼트 링크(가장 흔한 형태)
let parsed = parse(`http://192.168.219.131:17363/pair.html#t=${TOKEN}&n=LAFhvst&e=1791715401&v=2&pk=${APP_KEY}`);
ok(parsed && parsed.t === TOKEN, "프래그먼트 링크에서 토큰 추출");
ok(parsed && parsed.pk === APP_KEY, "프래그먼트 링크에서 앱 공개키 추출");
ok(parsed && parsed.n === "LAFhvst", "서버 표시 이름 추출");

// 2) DDNS/외부 주소여도 토큰은 그대로 (호스트는 무시)
parsed = parse(`http://hun17361.ddns.net:17363/pair.html#t=${TOKEN}&n=LAFhvst&pk=${APP_KEY}`);
ok(parsed && parsed.t === TOKEN, "DDNS 주소 링크도 동일하게 파싱");

// 3) 앱 딥링크
parsed = parse(`lafhvst://pair?v=2&n=LAFhvst&u=http%3A%2F%2F192.168.0.2%3A17363&t=${TOKEN}&pk=${APP_KEY}`);
ok(parsed && parsed.t === TOKEN && parsed.pk === APP_KEY, "lafhvst:// 딥링크 파싱");

// 4) 쿼리 형태
parsed = parse(`http://127.0.0.1:17363/pair.html?t=${TOKEN}`);
ok(parsed && parsed.t === TOKEN && parsed.pk === "", "쿼리 형태 파싱(공개키 없음)");

// 5) 토큰만
parsed = parse(TOKEN);
ok(parsed && parsed.t === TOKEN && parsed.source === "token", "토큰 단독 입력 허용");

// 6) URL 인코딩된 값
parsed = parse(`http://host/pair.html#t=${TOKEN}&n=LAF%20hvst&pk=${encodeURIComponent(APP_KEY)}`);
ok(parsed && parsed.n === "LAF hvst", "URL 인코딩된 이름 디코딩");

// 7) 여러 줄 붙여넣기 → 첫 줄 사용
parsed = parse(`  http://host/pair.html#t=${TOKEN}&pk=${APP_KEY}\n두번째 줄`);
ok(parsed && parsed.t === TOKEN, "여러 줄 붙여넣기에서 첫 줄만 사용");

// 8) 부정 케이스
ok(parse("") === null, "빈 입력 거부");
ok(parse("안녕하세요 페어링 링크 아님") === null, "일반 텍스트 거부");
ok(parse("http://host/pair.html#nothing=1") === null, "토큰 없는 링크 거부");
ok(parse("short") === null, "너무 짧은 토큰 거부");
ok(parse(null) === null, "null 입력 거부");

console.log("FAILURES: " + (failures.length ? failures.join(", ") : "none") + " (" + passed + " passed)");
process.exitCode = failures.length ? 1 : 0;
