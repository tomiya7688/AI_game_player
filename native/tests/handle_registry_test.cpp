#include "../src/handle_registry.hpp"

#include <cassert>
#include <future>
#include <memory>
#include <thread>

namespace {

// {
//   責務: [FakeState: 破棄された回数を数えるsession状態の代役]
//   フィールド: [destroyed: 破棄回数の出力先]
// }
struct FakeState {
    int* destroyed = nullptr;

    // {
    //   責務: [~FakeState: 破棄を記録する]
    //   処理: [破棄回数を1増やす]
    //   引数: []
    //   戻り値: []
    // }
    ~FakeState() {
        ++*destroyed;
    }
};

// {
//   責務: [FakeHandle: C ABIのsession handleの代役]
//   フィールド: [state: handleが所有する状態]
// }
struct FakeHandle {
    std::shared_ptr<FakeState> state;
};

}  // namespace

// {
//   責務: [main: 使用中の解放、解放後の使用、二重解放を順序固定で検査する]
//   処理: [別threadが状態を参照固定している間にhandleを解放し、状態が残ることと古いhandleの拒否を確かめる]
//   引数: []
//   戻り値: [int: 成功は0。失敗はassertで終了する]
// }
int main() {
    int destroyed = 0;
    kadoka::HandleRegistry<FakeHandle> registry;
    auto handle = std::make_unique<FakeHandle>(FakeHandle{std::make_shared<FakeState>()});
    handle->state->destroyed = &destroyed;
    const FakeHandle* stale_handle = handle.get();
    assert(registry.pin(stale_handle) == nullptr);
    registry.add(stale_handle);

    std::promise<void> pinned;
    std::promise<void> closed;
    auto closed_future = closed.get_future();
    std::thread caller([&] {
        const auto state = registry.pin(stale_handle);
        assert(state != nullptr);
        pinned.set_value();
        closed_future.wait();
        // 解放後も参照固定した状態は読み書きできる。
        assert(*state->destroyed == 0);
    });
    pinned.get_future().wait();

    const bool first_remove = registry.remove(stale_handle);
    assert(first_remove);
    handle.reset();
    assert(destroyed == 0);
    assert(registry.pin(stale_handle) == nullptr);
    const bool second_remove = registry.remove(stale_handle);
    assert(!second_remove);
    closed.set_value();
    caller.join();

    assert(destroyed == 1);
    return first_remove && !second_remove && destroyed == 1 ? 0 : 1;
}
