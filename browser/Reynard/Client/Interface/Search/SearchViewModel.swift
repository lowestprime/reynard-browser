//
//  SearchViewModel.swift
//  Reynard
//
//  Created by Minh Ton on 11/6/26.
//

import Foundation

struct SearchResults {
    var query: String
    var bestMatch: UserDataSearchResult?
    var topDomainCompletions: [String]
    var completions: [String]
    var userDataResults: [UserDataSearchResult]
    
    static let empty = SearchResults(
        query: "",
        bestMatch: nil,
        topDomainCompletions: [],
        completions: [],
        userDataResults: []
    )
}

final class SearchViewModel {
    private enum Timing {
        static let remoteDebounce: TimeInterval = 0.18
    }

    var resultsDidChange: ((SearchResults) -> Void)?
    private(set) var allowsRemoteSuggestions = false
    var searchSuggestionProvider: SearchCompletion.Provider {
        return searchCompletion.provider
    }
    
    private let userDataSearch: UserDataSearch
    private let topDomainCompletion: TopDomainCompletion
    private var searchCompletion: SearchCompletion
    private var requestID = 0
    private var completionTask: URLSessionDataTask?
    private var completionWorkItem: DispatchWorkItem?
    private var results = SearchResults.empty
    
    init(
        userDataSearch: UserDataSearch = UserDataSearch(),
        topDomainCompletion: TopDomainCompletion = TopDomainCompletion(),
        searchCompletion: SearchCompletion = SearchCompletion(provider: Prefs.SearchSettings.searchSuggestionProvider)
    ) {
        self.userDataSearch = userDataSearch
        self.topDomainCompletion = topDomainCompletion
        self.searchCompletion = searchCompletion
    }
    
    deinit {
        completionTask?.cancel()
        completionWorkItem?.cancel()
    }
    
    func clear() {
        requestID += 1
        cancelRemoteCompletions()
        allowsRemoteSuggestions = false
        results = .empty
        resultsDidChange?(.empty)
    }
    
    func updateQuery(
        _ query: String,
        openTabs: [UserDataSearch.OpenTab],
        allowRemoteSuggestions: Bool
    ) {
        guard !query.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
            clear()
            return
        }
        
        requestID += 1
        let activeRequestID = requestID
        cancelRemoteCompletions()
        allowsRemoteSuggestions = allowRemoteSuggestions
        updateSearchCompletionProviderIfNeeded()
        // Publish local domains immediately; never retain a previous query's results.
        results = SearchResults(
            query: query,
            bestMatch: nil,
            topDomainCompletions: topDomainCompletion.completions(for: query, limit: 4),
            completions: [],
            userDataResults: []
        )
        resultsDidChange?(results)
        
        DispatchQueue.global(qos: .userInitiated).async { [weak self] in
            guard let self else {
                return
            }
            
            let userData = self.userDataSearch.search(query: query, openTabs: openTabs)
            
            DispatchQueue.main.async {
                guard activeRequestID == self.requestID else {
                    return
                }
                
                self.results.bestMatch = userData.bestMatch
                self.results.userDataResults = userData.results
                self.resultsDidChange?(self.results)
            }
        }
        
        // Local matches remain available when online suggestions are disabled.
        guard allowRemoteSuggestions else { return }
        let workItem = DispatchWorkItem { [weak self] in
            guard let self,
                  activeRequestID == self.requestID,
                  self.allowsRemoteSuggestions else {
                return
            }
            self.completionWorkItem = nil
            self.completionTask = self.searchCompletion.fetchCompletions(for: query) { [weak self] completions in
                DispatchQueue.main.async {
                    guard let self,
                          activeRequestID == self.requestID,
                          self.allowsRemoteSuggestions else {
                        return
                    }
                    self.completionTask = nil
                    self.results.completions = completions
                    self.resultsDidChange?(self.results)
                }
            }
        }
        completionWorkItem = workItem
        DispatchQueue.main.asyncAfter(deadline: .now() + Timing.remoteDebounce, execute: workItem)
    }

    private func cancelRemoteCompletions() {
        completionWorkItem?.cancel()
        completionWorkItem = nil
        completionTask?.cancel()
        completionTask = nil
    }
    
    private func updateSearchCompletionProviderIfNeeded() {
        let provider = Prefs.SearchSettings.searchSuggestionProvider
        guard searchCompletion.provider != provider else {
            return
        }
        
        searchCompletion = SearchCompletion(provider: provider)
    }
}
