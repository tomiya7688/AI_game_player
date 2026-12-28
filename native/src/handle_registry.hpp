#pragma once

#include <memory>
#include <mutex>
#include <set>

namespace kadoka {

// {
//   責務: [HandleRegistry: 開いているC ABI handleを記録し、解放と使用中の参照を同期する]
//   フィールド: [mutex_: 登録とhandle参照の排他, handles_: 解放されていないhandleの集合。状態は所有しない]
//   補足: [Handleはshared_ptr型のstateを持つ。台帳にないpointerは参照しない]
// }
template <typename Handle>
class HandleRegistry {
public:
    // {
    //   責務: [add: 作成したhandleを使用可能として登録する]
    //   処理: [lock内で集合へ追加する]
    //   引数: [handle: 呼び出し元が所有するhandle]
    //   戻り値: []
    // }
    void add(const Handle* handle) {
        const std::lock_guard lock(mutex_);
        handles_.insert(handle);
    }

    // {
    //   責務: [pin: 開いているhandleの状態を、並行する解放より長く生かして返す]
    //   処理: [lock内で登録を確かめてstateのshared_ptrを複製する]
    //   引数: [handle: 呼び出し元が渡したpointer。解放済みでもよい]
    //   戻り値: [shared_ptr: 状態の参照。登録がなければnull]
    // }
    decltype(Handle::state) pin(const Handle* handle) {
        const std::lock_guard lock(mutex_);
        if (handles_.count(handle) == 0u) {
            return nullptr;
        }
        return handle->state;
    }

    // {
    //   責務: [remove: handleの解放権を1人の呼び出し元へ渡す]
    //   処理: [lock内で登録を外す]
    //   引数: [handle: 解放したいpointer。解放済みでもよい]
    //   戻り値: [bool: この呼び出しが登録を外した場合だけtrue]
    // }
    bool remove(const Handle* handle) {
        const std::lock_guard lock(mutex_);
        return handles_.erase(handle) != 0u;
    }

private:
    std::mutex mutex_;
    std::set<const Handle*> handles_;
};

}  // namespace kadoka
